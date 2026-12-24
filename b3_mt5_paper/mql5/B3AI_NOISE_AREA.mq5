//+------------------------------------------------------------------+
//| B3AI_NOISE_AREA.mq5                                               |
//| Momentum intradiário "Noise Area" para WIN.                       |
//| Estratégia de Zarattini, Aziz & Barbon (2024), "Beat the Market: |
//| An Effective Intraday Momentum Strategy for S&P500 ETF (SPY)",   |
//| SFI Research Paper 24-97. Regras do artigo, sem otimização:       |
//|  sigma_k = média em N pregões de |fech. no checkpoint k / abertura - 1| |
//|  banda sup = max(abertura, fech. anterior) * (1 + sigma_k)        |
//|  banda inf = min(abertura, fech. anterior) * (1 - sigma_k)        |
//|  fechou acima da banda sup -> COMPRA; abaixo da inf -> VENDA      |
//|  stop móvel = max(banda sup, VWAP) / min(banda inf, VWAP),        |
//|  enviado ao servidor e só apertado; zera no fim do pregão.        |
//| Lógica espelhada em b3_mt5_paper/scalper/literatura.py::noise_area |
//| (intrabar_stop=True).                                             |
//|                                                                  |
//| MODOS: PAPER (padrão, sem ordens) | DEMO (só conta demo/testador) |
//|        REAL (exige InpConfirmacaoReal = "EU ACEITO O RISCO",      |
//|        lote <= InpLotesMaxReal e limite diário em R$).            |
//|                                                                  |
//| AVISO: no Ibovespa 2024-2026 (barras de 1 h) o resultado foi      |
//| ~R$ 2,90/dia por contrato, t = 0,77: SEM evidência de lucro.      |
//| Valide no Strategy Tester com ticks reais do WIN antes de operar. |
//+------------------------------------------------------------------+
#property copyright "B3 AI"
#property version   "1.10"
#property description "Noise Area (Zarattini, Aziz & Barbon 2024) para WIN - PAPER/DEMO/REAL."

#include <Trade\Trade.mqh>

enum ENUM_NA_MODO
  {
   NA_PAPER = 0,   // PAPER (simulado, sem ordens)
   NA_DEMO  = 1,   // DEMO (ordens só em conta demo/testador)
   NA_REAL  = 2    // REAL (dinheiro de verdade - exige confirmação)
  };

input group "Modo"
input ENUM_NA_MODO     InpModo            = NA_PAPER;
input long             InpMagic           = 20261210;
input double           InpLotes           = 1.0;

input group "Conta REAL (só vale com InpModo = REAL)"
input string           InpConfirmacaoReal = "";      // digite exatamente: EU ACEITO O RISCO
input double           InpLotesMaxReal    = 2.0;
input double           InpPerdaMaxDiaBRL  = 100.0;   // o risco da nova operação precisa caber no que sobra

input group "Estratégia (artigo)"
input ENUM_TIMEFRAMES  InpTF              = PERIOD_M30;  // intervalo entre checkpoints (artigo: 30 min)
input int              InpLookback        = 14;          // pregões para a área de ruído (artigo: 14)
input bool             InpVWAPComVolume   = true;        // WIN tem volume real; false = TWAP (igual ao teste)

input group "Risco"
input int              InpMaxTradesDia    = 6;
input double           InpSpreadMaxPts    = 10;

input group "Notícias"
input bool             InpFiltroFOMC      = true;     // não abre operação a partir do horário abaixo em dia de FOMC
input string           InpFOMCBloqueioDe  = "14:30";  // horário do servidor (anúncio: 14:00 ET = 15:00/16:00 BRT)
input string           InpFOMCExtras      = "";       // datas extras "AAAA.MM.DD,AAAA.MM.DD" (reuniões extraordinárias)

input group "Horário (servidor) - confira o horário vigente do WIN"
input string           InpAbertura        = "09:00";  // início da sessão regular (âncora da banda e da VWAP)
input string           InpUltimaEntrada   = "17:00";
input string           InpZeragem         = "17:30";

input group "Registro"
input string           InpArquivoCSV      = "B3AI_NOISE_AREA_TRADES.csv";

#define CONFIRMACAO_REAL "EU ACEITO O RISCO"

CTrade   g_trade;
datetime g_lastBar   = 0;
string   g_day       = "";
int      g_tradesDia = 0;
double   g_dayBRL    = 0.0;
int      g_side      = 0;
double   g_entry     = 0.0;
double   g_stop      = 0.0;
double   g_riskPts   = 0.0;
datetime g_openTime  = 0;
double   g_tick      = 5.0;

string GV(const string k) { return "B3NA_" + IntegerToString(InpMagic) + "_" + k; }
string ModoNome() { return InpModo == NA_REAL ? "REAL" : (InpModo == NA_DEMO ? "DEMO" : "PAPER"); }
bool   EnviaOrdens() { return InpModo != NA_PAPER; }

int MinutesOf(const string hhmm)
  {
   string p[];
   if(StringSplit(hhmm, ':', p) != 2)
      return -1;
   return (int)StringToInteger(p[0]) * 60 + (int)StringToInteger(p[1]);
  }
int    MinuteOfDay(const datetime t) { MqlDateTime s; TimeToStruct(t, s); return s.hour * 60 + s.min; }
string DayKey(const datetime t) { return TimeToString(t, TIME_DATE); }
double RoundTick(const double px) { return MathRound(px / g_tick) * g_tick; }
double ValorPonto()
  {
   double tv = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE), ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   return (tv > 0 && ts > 0) ? tv / ts : 0.20;
  }

//--- Filtro de notícia: decisões do FOMC (federalreserve.gov, reuniões agendadas 2024-2027).
// Nas 2 últimas horas de dia de FOMC o Ibovespa teve o dobro da volatilidade (29,6 bp × 14,4 bp por hora).
string g_fomc[] = {
   "2024.01.31", "2024.03.20", "2024.05.01", "2024.06.12", "2024.07.31", "2024.09.18",
   "2024.11.07", "2024.12.18", "2025.01.29", "2025.03.19", "2025.05.07", "2025.06.18",
   "2025.07.30", "2025.09.17", "2025.10.29", "2025.12.10", "2026.01.28", "2026.03.18",
   "2026.04.29", "2026.06.17", "2026.07.29", "2026.09.16", "2026.10.28", "2026.12.09",
   "2027.01.27", "2027.03.17", "2027.04.28", "2027.06.09", "2027.07.28", "2027.09.15",
   "2027.10.27", "2027.11.17"
  };

bool BloqueioFOMC()
  {
   if(!InpFiltroFOMC || MinuteOfDay(TimeCurrent()) < MinutesOf(InpFOMCBloqueioDe))
      return false;
   string today = TimeToString(TimeCurrent(), TIME_DATE);
   for(int i = 0; i < ArraySize(g_fomc); i++)
      if(g_fomc[i] == today)
         return true;
   string extra[];
   int n = StringSplit(InpFOMCExtras, ',', extra);
   for(int i = 0; i < n; i++)
     {
      StringTrimLeft(extra[i]);
      StringTrimRight(extra[i]);
      if(extra[i] == today)
         return true;
     }
   return false;
  }

//--- persistência
void SaveState()
  {
   GlobalVariableSet(GV("day"), (double)StringToTime(g_day));
   GlobalVariableSet(GV("trades"), g_tradesDia);
   GlobalVariableSet(GV("dayBRL"), g_dayBRL);
   GlobalVariableSet(GV("side"), g_side);
   GlobalVariableSet(GV("entry"), g_entry);
   GlobalVariableSet(GV("stop"), g_stop);
   GlobalVariableSet(GV("risk"), g_riskPts);
   GlobalVariableSet(GV("open"), (double)g_openTime);
  }
void LoadState()
  {
   if(!GlobalVariableCheck(GV("day")) || DayKey((datetime)GlobalVariableGet(GV("day"))) != DayKey(TimeCurrent()))
      return;
   g_day       = DayKey(TimeCurrent());
   g_tradesDia = (int)GlobalVariableGet(GV("trades"));
   g_dayBRL    = GlobalVariableGet(GV("dayBRL"));
   g_side      = (int)GlobalVariableGet(GV("side"));
   g_entry     = GlobalVariableGet(GV("entry"));
   g_stop      = GlobalVariableGet(GV("stop"));
   g_riskPts   = GlobalVariableGet(GV("risk"));
   g_openTime  = (datetime)GlobalVariableGet(GV("open"));
  }

//--- CSV compatível com tools/analisar_paper_trades.py
void LogTrade(const double exitPx, const string reason)
  {
   int h = FileOpen(InpArquivoCSV, FILE_READ | FILE_WRITE | FILE_CSV | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ, ';');
   if(h == INVALID_HANDLE)
      return;
   if(FileSize(h) == 0)
      FileWrite(h, "data_entrada", "data_saida", "simbolo", "direcao", "entrada", "saida",
                "stop_pontos", "pontos", "contratos", "motivo", "modo");
   FileSeek(h, 0, SEEK_END);
   FileWrite(h, TimeToString(g_openTime, TIME_DATE | TIME_MINUTES), TimeToString(TimeCurrent(), TIME_DATE | TIME_MINUTES),
             _Symbol, (g_side > 0 ? "BUY" : "SELL"), DoubleToString(g_entry, _Digits), DoubleToString(exitPx, _Digits),
             DoubleToString(g_riskPts, 0), DoubleToString((exitPx - g_entry) * g_side, 0), DoubleToString(InpLotes, 0),
             reason, ModoNome());
   FileClose(h);
  }
void RegisterExit(const double px, const string reason)
  {
   if(g_side == 0)
      return;
   LogTrade(px, reason);
   g_dayBRL += (px - g_entry) * g_side * ValorPonto() * InpLotes;
   PrintFormat("B3AI_NOISE_AREA %s: saída %s a %.0f (%+.0f pts)", ModoNome(), reason, px, (px - g_entry) * g_side);
   g_side = 0;
   SaveState();
  }

//+------------------------------------------------------------------+
//| Área de ruído no último checkpoint fechado                       |
//+------------------------------------------------------------------+
bool NoiseArea(double &ub, double &lb, double &vwap, double &closeK)
  {
   MqlRates r[];
   ArraySetAsSeries(r, false);
   int perDay = (int)(1440 / (PeriodSeconds(InpTF) / 60));
   int got = CopyRates(_Symbol, InpTF, 0, perDay * (InpLookback + 8) * 2, r);
   if(got < 50)
      return false;
   int last = got - 2;                                       // último checkpoint FECHADO
   int a = MinutesOf(InpAbertura), z = MinutesOf(InpZeragem);
   // agrupa por pregão (só barras da sessão)
   string keys[];
   int    firstIdx[], count[];
   int    nd = 0;
   for(int i = 0; i <= last; i++)
     {
      int m = MinuteOfDay(r[i].time);
      if(m < a || m >= z)
         continue;
      string k = DayKey(r[i].time);
      if(nd == 0 || keys[nd - 1] != k)
        {
         nd++;
         ArrayResize(keys, nd);
         ArrayResize(firstIdx, nd);
         ArrayResize(count, nd);
         keys[nd - 1] = k;
         firstIdx[nd - 1] = i;
         count[nd - 1] = 0;
        }
      count[nd - 1]++;
     }
   if(nd < InpLookback + 2 || keys[nd - 1] != DayKey(r[last].time))
      return false;
   int today = nd - 1;
   int k = count[today] - 1;                                // índice do checkpoint de hoje
   double openT = r[firstIdx[today]].open;
   // sigma_k: média dos N pregões anteriores com pelo menos k+1 barras
   double sum = 0;
   int used = 0;
   for(int d = today - 1; d >= 0 && used < InpLookback; d--)
     {
      if(count[d] <= k)
         continue;
      double o = r[firstIdx[d]].open;
      sum += MathAbs(r[firstIdx[d] + k].close / o - 1.0);
      used++;
     }
   if(used < InpLookback)
      return false;
   double sigma = sum / used;
   double prevClose = r[firstIdx[today - 1] + count[today - 1] - 1].close;
   ub = MathMax(openT, prevClose) * (1.0 + sigma);
   lb = MathMin(openT, prevClose) * (1.0 - sigma);
   double num = 0, den = 0;
   for(int i = firstIdx[today]; i <= last; i++)
     {
      double w = InpVWAPComVolume ? (double)MathMax(r[i].real_volume, r[i].tick_volume) : 1.0;
      num += (r[i].high + r[i].low + r[i].close) / 3.0 * w;
      den += w;
     }
   vwap = den > 0 ? num / den : openT;
   closeK = r[last].close;
   return true;
  }

//+------------------------------------------------------------------+
bool BrokerPositionOpen()
  {
   return PositionSelect(_Symbol) && PositionGetInteger(POSITION_MAGIC) == InpMagic;
  }
double LastExitPriceFromHistory()
  {
   if(!HistorySelect(g_openTime - 60, TimeCurrent() + 60))
      return 0.0;
   for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
     {
      ulong d = HistoryDealGetTicket(i);
      if(HistoryDealGetString(d, DEAL_SYMBOL) == _Symbol && HistoryDealGetInteger(d, DEAL_MAGIC) == InpMagic &&
         HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_OUT)
         return HistoryDealGetDouble(d, DEAL_PRICE);
     }
   return 0.0;
  }
void ClosePosition(const string reason)
  {
   double px = g_side > 0 ? SymbolInfoDouble(_Symbol, SYMBOL_BID) : SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(EnviaOrdens() && BrokerPositionOpen())
     {
      if(!g_trade.PositionClose(_Symbol))
        {
         Print("B3AI_NOISE_AREA: falha ao zerar, retcode ", g_trade.ResultRetcode());
         return;
        }
      if(g_trade.ResultPrice() > 0)
         px = g_trade.ResultPrice();
     }
   RegisterExit(px, reason);
  }

//--- stop por tick (PAPER) e detecção de stop executado no servidor (DEMO/REAL)
void WatchStop()
  {
   if(g_side == 0)
      return;
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID), ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(EnviaOrdens())
     {
      if(!BrokerPositionOpen())
        {
         double px = LastExitPriceFromHistory();
         RegisterExit(px > 0 ? px : (g_side > 0 ? bid : ask), "stop");
        }
      return;
     }
   if((g_side > 0 && bid <= g_stop) || (g_side < 0 && ask >= g_stop))
      RegisterExit(g_side > 0 ? bid : ask, "stop");
  }

void Checkpoint()
  {
   double ub, lb, vwap, c;
   if(!NoiseArea(ub, lb, vwap, c))
      return;
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID), ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);

   if(g_side != 0)                                          // stop móvel: só aperta
     {
      double s = g_side > 0 ? RoundTick(MathMax(ub, vwap)) : RoundTick(MathMin(lb, vwap));
      bool breach = (g_side > 0 && c < s) || (g_side < 0 && c > s);
      if(breach)
        { ClosePosition("stop_movel"); return; }
      bool tighter = (g_side > 0 && s > g_stop) || (g_side < 0 && s < g_stop);
      if(tighter)
        {
         if(EnviaOrdens() && BrokerPositionOpen() && !g_trade.PositionModify(_Symbol, s, 0.0))
            Print("B3AI_NOISE_AREA: falha ao mover stop, retcode ", g_trade.ResultRetcode());
         g_stop = s;
         SaveState();
        }
      return;
     }

   int now = MinuteOfDay(TimeCurrent());
   if(g_tradesDia >= InpMaxTradesDia || now >= MinutesOf(InpUltimaEntrada) || ask - bid > InpSpreadMaxPts)
      return;
   if(InpPerdaMaxDiaBRL > 0 && g_dayBRL <= -InpPerdaMaxDiaBRL)
      return;
   if(BloqueioFOMC())
      return;                                    // reta final de dia de FOMC: volatilidade dobrada
   int side = c > ub ? 1 : (c < lb ? -1 : 0);
   if(side == 0)
      return;
   double entry = side > 0 ? ask : bid;
   double sl = side > 0 ? RoundTick(MathMax(ub, vwap)) : RoundTick(MathMin(lb, vwap));
   double riskPts = (entry - sl) * side;
   if(riskPts < g_tick)
      return;                                                // stop do lado errado do preço: não entra
   if(InpPerdaMaxDiaBRL > 0 && g_dayBRL - riskPts * ValorPonto() * InpLotes < -InpPerdaMaxDiaBRL)
     {
      PrintFormat("B3AI_NOISE_AREA: sinal ignorado - risco de %.0f pts não cabe no limite restante do dia.", riskPts);
      return;
     }
   if(EnviaOrdens())
     {
      bool ok = side > 0 ? g_trade.Buy(InpLotes, _Symbol, 0.0, sl, 0.0, "B3AI noise area")
                         : g_trade.Sell(InpLotes, _Symbol, 0.0, sl, 0.0, "B3AI noise area");
      if(!ok || (g_trade.ResultRetcode() != TRADE_RETCODE_DONE && g_trade.ResultRetcode() != TRADE_RETCODE_PLACED))
        {
         Print("B3AI_NOISE_AREA: ordem recusada, retcode ", g_trade.ResultRetcode(), " ", g_trade.ResultRetcodeDescription());
         return;
        }
      if(g_trade.ResultPrice() > 0)
         entry = g_trade.ResultPrice();
     }
   g_side = side;
   g_entry = entry;
   g_stop = sl;
   g_riskPts = MathAbs(entry - sl);
   g_openTime = TimeCurrent();
   g_tradesDia++;
   SaveState();
   PrintFormat("B3AI_NOISE_AREA %s: %s %.0f stop %.0f (banda %.0f/%.0f, VWAP %.0f)", ModoNome(),
               side > 0 ? "COMPRA" : "VENDA", entry, sl, ub, lb, vwap);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   bool tester = MQLInfoInteger(MQL_TESTER) || MQLInfoInteger(MQL_OPTIMIZATION);
   bool real = (ENUM_ACCOUNT_TRADE_MODE)AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_REAL;
   if(InpModo == NA_DEMO && real && !tester)
     {
      Alert("B3AI_NOISE_AREA: conta REAL com InpModo = DEMO. Para operar nela use InpModo = REAL.");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpModo == NA_REAL)
     {
      if(InpConfirmacaoReal != CONFIRMACAO_REAL)
        { Alert("B3AI_NOISE_AREA: modo REAL exige InpConfirmacaoReal = \"" + CONFIRMACAO_REAL + "\"."); return INIT_PARAMETERS_INCORRECT; }
      if(InpLotes > InpLotesMaxReal)
        { Alert("B3AI_NOISE_AREA: InpLotes acima de InpLotesMaxReal."); return INIT_PARAMETERS_INCORRECT; }
      if(InpPerdaMaxDiaBRL <= 0)
        { Alert("B3AI_NOISE_AREA: modo REAL exige InpPerdaMaxDiaBRL > 0."); return INIT_PARAMETERS_INCORRECT; }
      if(!tester)
         Alert(StringFormat("B3AI_NOISE_AREA: MODO REAL ATIVO em %s, %.0f lote(s), perda máx. do dia R$ %.2f. "
                            "O backtest NÃO mostrou lucro estatisticamente confiável.", _Symbol, InpLotes, InpPerdaMaxDiaBRL));
     }
   if(InpLotes <= 0 || InpLookback < 2 || MinutesOf(InpAbertura) < 0 || MinutesOf(InpUltimaEntrada) < 0 || MinutesOf(InpZeragem) < 0)
     { Alert("B3AI_NOISE_AREA: parâmetros inválidos."); return INIT_PARAMETERS_INCORRECT; }
   g_tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(g_tick <= 0)
      g_tick = 5.0;
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints((ulong)(InpSpreadMaxPts / _Point));
   g_trade.SetTypeFillingBySymbol(_Symbol);
   g_day = DayKey(TimeCurrent());
   LoadState();
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason) { SaveState(); Comment(""); }

void OnTick()
  {
   string today = DayKey(TimeCurrent());
   if(today != g_day)
     { g_day = today; g_tradesDia = 0; g_dayBRL = 0.0; SaveState(); }

   WatchStop();
   if(g_side != 0 && MinuteOfDay(TimeCurrent()) >= MinutesOf(InpZeragem))
      ClosePosition("fim");

   datetime bar = iTime(_Symbol, InpTF, 0);
   if(bar != g_lastBar)
     {
      g_lastBar = bar;
      if(MinuteOfDay(TimeCurrent()) < MinutesOf(InpZeragem))
         Checkpoint();
     }

   Comment(StringFormat("B3AI NOISE AREA | %s | %s\nOperações hoje %d/%d | R$ do dia %+.2f (limite %.2f)\n%s",
                        InpModo == NA_PAPER ? "PAPER ONLY" : ModoNome(), EnumToString(InpTF), g_tradesDia, InpMaxTradesDia,
                        g_dayBRL, InpPerdaMaxDiaBRL,
                        g_side == 0 ? "Sem posição" :
                        StringFormat("%s %.0f | stop móvel %.0f", g_side > 0 ? "COMPRADO" : "VENDIDO", g_entry, g_stop)));
  }
//+------------------------------------------------------------------+
