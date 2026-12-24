//+------------------------------------------------------------------+
//| B3AI_SCALPER_VWAP.mq5                                            |
//| Scalper de reversão à VWAP para WIN (mini índice B3).             |
//|                                                                  |
//| Lógica idêntica a b3_mt5_paper/scalper/backtest.py::s_vwap_revert |
//|  - barra fechada acima de VWAP + Dev×ATR e virando para baixo →   |
//|    VENDA; espelho para COMPRA. Entrada na abertura da barra       |
//|    seguinte. Stop = máx(StopATR×ATR; StopMin), alvo = AlvoR × stop,|
//|    saída por tempo (N barras), zeragem no fim do pregão.          |
//|  - ATR de Wilder e VWAP da sessão (TWAP por padrão, como testado). |
//|                                                                  |
//| MODOS                                                            |
//|  PAPER: simula, não envia ordem nenhuma.                          |
//|  DEMO : envia ordens SOMENTE em conta demo ou no Strategy Tester. |
//|  REAL : envia ordens na conta real. Exige InpConfirmacaoReal =    |
//|         "EU ACEITO O RISCO", lote <= InpLotesMaxReal e limite de  |
//|         perda diária em R$ (InpPerdaMaxDiaBRL).                   |
//|                                                                  |
//| AVISO: no backtest com o Ibovespa (60 pregões) o resultado líquido|
//| NÃO foi estatisticamente diferente de zero. Valide no Strategy    |
//| Tester com ticks reais do WIN antes de qualquer conclusão.        |
//+------------------------------------------------------------------+
#property copyright "B3 AI"
#property version   "1.38"
#property description "Scalper VWAP para WIN - PAPER/DEMO/REAL (REAL exige confirmacao)."

#include <Trade\Trade.mqh>

enum ENUM_B3_MODO
  {
   MODO_PAPER = 0,   // PAPER (simulado, sem ordens)
   MODO_DEMO  = 1,   // DEMO (ordens só em conta demo/testador)
   MODO_REAL  = 2    // REAL (dinheiro de verdade - exige confirmação)
  };

enum ENUM_B3_FILTRO_DIA
  {
   FILTRO_NENHUM  = 0,  // nenhum (versão até a v1.20)
   FILTRO_A_FAVOR = 1,  // só a favor da direção do dia (REJEITADO no backtest)
   FILTRO_CONTRA  = 2   // só contra a direção do dia (PADRÃO desde a v1.30)
  };

input group "Modo"
input ENUM_B3_MODO     InpModo            = MODO_PAPER;
input long             InpMagic           = 20261209;
input double           InpLotes           = 1.0;

input group "Conta REAL (só vale com InpModo = REAL)"
input string           InpConfirmacaoReal = "";      // digite exatamente: EU ACEITO O RISCO
input double           InpLotesMaxReal    = 2.0;     // trava: lote acima disto não inicia
input double           InpPerdaMaxDiaBRL  = 100.0;   // perda do dia (R$) que desliga as entradas

input group "Sinal"
input ENUM_TIMEFRAMES  InpTF              = PERIOD_M5;
input double           InpDevATR          = 2.5;   // afastamento mínimo da VWAP em ATR
input int              InpATRPeriodo      = 14;
input int              InpBarrasAquec     = 6;     // barras da sessão antes do 1º sinal
input bool             InpVWAPComVolume   = false; // false = TWAP (igual ao backtest)
input ENUM_B3_FILTRO_DIA InpFiltroDia     = FILTRO_CONTRA; // padrão: só opera contra a direção do dia

input group "Saída"
input double           InpStopATR         = 1.5;
input double           InpStopMinPts      = 50;
input double           InpAlvoR           = 1.0;
input bool             InpAlvoNaVWAP      = false; // experimental: alvo = VWAP no sinal (ignora InpAlvoR)
input int              InpSaidaBarras     = 6;

input group "Risco"
input int              InpMaxTradesDia    = 4;
input double           InpStopDiarioR     = -2.0;
input double           InpSpreadMaxPts    = 10;   // 2 ticks: livro ralo = slippage maior

input group "Notícias"
input bool             InpFiltroFOMC      = true;     // não abre operação a partir do horário abaixo em dia de FOMC
input string           InpFOMCBloqueioDe  = "14:30";  // horário do servidor (anúncio: 14:00 ET = 15:00/16:00 BRT)
input string           InpFOMCExtras      = "";       // datas extras "AAAA.MM.DD,AAAA.MM.DD" (reuniões extraordinárias)

input group "Horário (servidor)"
input string           InpInicio          = "10:00";  // âncora da VWAP e início dos sinais
input string           InpUltimaEntrada   = "16:30";
input string           InpZeragem         = "16:55";

input group "Registro"
input string           InpArquivoCSV      = "B3AI_SCALPER_TRADES.csv";

//--- estado
CTrade   g_trade;
datetime g_lastBar   = 0;
string   g_day       = "";
int      g_tradesDia = 0;
double   g_dayR      = 0.0;
// posição (PAPER ou espelho da DEMO)
int      g_side      = 0;       // +1 compra, -1 venda, 0 zerado
double   g_entry     = 0.0;
double   g_stop      = 0.0;
double   g_target    = 0.0;
double   g_riskPts   = 0.0;
datetime g_openTime  = 0;
double   g_tick      = 5.0;

string GV(const string k) { return "B3SC_" + IntegerToString(InpMagic) + "_" + k; }

#define CONFIRMACAO_REAL "EU ACEITO O RISCO"

string ModoNome()
  {
   if(InpModo == MODO_REAL)
      return "REAL";
   return InpModo == MODO_DEMO ? "DEMO" : "PAPER";
  }

bool EnviaOrdens() { return InpModo != MODO_PAPER; }

double g_dayBRL = 0.0;   // resultado realizado do dia, em R$

// R$ por ponto por lote (WIN: 0,20) a partir da especificação do símbolo
double ValorPonto()
  {
   double tv = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   return (tv > 0 && ts > 0) ? tv / ts : 0.20;
  }

//+------------------------------------------------------------------+
int MinutesOf(const string hhmm)
  {
   string parts[];
   if(StringSplit(hhmm, ':', parts) != 2)
      return -1;
   return (int)StringToInteger(parts[0]) * 60 + (int)StringToInteger(parts[1]);
  }

int MinuteOfDay(const datetime t)
  {
   MqlDateTime s;
   TimeToStruct(t, s);
   return s.hour * 60 + s.min;
  }

string DayKey(const datetime t) { return TimeToString(t, TIME_DATE); }

double RoundTick(const double price) { return MathRound(price / g_tick) * g_tick; }

double RoundPts(const double pts) { return MathMax(g_tick, MathRound(pts / g_tick) * g_tick); }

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

//+------------------------------------------------------------------+
//| Persistência: sobrevive a reinício do terminal                   |
//+------------------------------------------------------------------+
void SaveState()
  {
   GlobalVariableSet(GV("day"), (double)StringToTime(g_day));
   GlobalVariableSet(GV("trades"), g_tradesDia);
   GlobalVariableSet(GV("dayR"), g_dayR);
   GlobalVariableSet(GV("dayBRL"), g_dayBRL);
   GlobalVariableSet(GV("side"), g_side);
   GlobalVariableSet(GV("entry"), g_entry);
   GlobalVariableSet(GV("stop"), g_stop);
   GlobalVariableSet(GV("target"), g_target);
   GlobalVariableSet(GV("risk"), g_riskPts);
   GlobalVariableSet(GV("open"), (double)g_openTime);
  }

void LoadState()
  {
   if(!GlobalVariableCheck(GV("day")))
      return;
   string saved = DayKey((datetime)GlobalVariableGet(GV("day")));
   if(saved != DayKey(TimeCurrent()))
      return;                                    // outro dia: começa zerado
   g_day       = saved;
   g_tradesDia = (int)GlobalVariableGet(GV("trades"));
   g_dayR      = GlobalVariableGet(GV("dayR"));
   g_dayBRL    = GlobalVariableCheck(GV("dayBRL")) ? GlobalVariableGet(GV("dayBRL")) : 0.0;
   g_side      = (int)GlobalVariableGet(GV("side"));
   g_entry     = GlobalVariableGet(GV("entry"));
   g_stop      = GlobalVariableGet(GV("stop"));
   g_target    = GlobalVariableGet(GV("target"));
   g_riskPts   = GlobalVariableGet(GV("risk"));
   g_openTime  = (datetime)GlobalVariableGet(GV("open"));
  }

//+------------------------------------------------------------------+
//| CSV compatível com tools/analisar_paper_trades.py                |
//+------------------------------------------------------------------+
void LogTrade(const double exitPx, const string reason)
  {
   int h = FileOpen(InpArquivoCSV, FILE_READ | FILE_WRITE | FILE_CSV | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ, ';');
   if(h == INVALID_HANDLE)
     {
      Print("B3AI_SCALPER: não abriu o CSV, erro ", GetLastError());
      return;
     }
   if(FileSize(h) == 0)
      FileWrite(h, "data_entrada", "data_saida", "simbolo", "direcao", "entrada", "saida",
                "stop_pontos", "pontos", "contratos", "motivo", "modo");
   FileSeek(h, 0, SEEK_END);
   double pts = (exitPx - g_entry) * g_side;
   FileWrite(h, TimeToString(g_openTime, TIME_DATE | TIME_MINUTES), TimeToString(TimeCurrent(), TIME_DATE | TIME_MINUTES),
             _Symbol, (g_side > 0 ? "BUY" : "SELL"), DoubleToString(g_entry, _Digits), DoubleToString(exitPx, _Digits),
             DoubleToString(g_riskPts, 0), DoubleToString(pts, 0), DoubleToString(InpLotes, 0), reason,
             ModoNome());
   FileClose(h);
  }

void RegisterExit(const double exitPx, const string reason)
  {
   if(g_side == 0)
      return;
   LogTrade(exitPx, reason);
   if(g_riskPts > 0)
      g_dayR += (exitPx - g_entry) * g_side / g_riskPts;
   g_dayBRL += (exitPx - g_entry) * g_side * ValorPonto() * InpLotes;
   PrintFormat("B3AI_SCALPER %s: saída %s a %.0f (%+.0f pts)", ModoNome(),
               reason, exitPx, (exitPx - g_entry) * g_side);
   g_side = 0;
   SaveState();
  }

//+------------------------------------------------------------------+
//| Indicadores sobre barras fechadas, cronológicas                  |
//+------------------------------------------------------------------+
double WilderATR(const MqlRates &r[], const int last)
  {
   double a = 0.0;
   bool   init = false;
   for(int i = 0; i <= last; i++)
     {
      double tr = r[i].high - r[i].low;
      if(i > 0)
         tr = MathMax(tr, MathMax(MathAbs(r[i].high - r[i - 1].close), MathAbs(r[i].low - r[i - 1].close)));
      if(!init)
        {
         a = tr;
         init = true;
        }
      else
         a += (tr - a) / InpATRPeriodo;
     }
   return a;
  }

double SessionVWAP(const MqlRates &r[], const int first, const int last)
  {
   double num = 0.0, den = 0.0;
   for(int i = first; i <= last; i++)
     {
      double tp = (r[i].high + r[i].low + r[i].close) / 3.0;
      double w  = InpVWAPComVolume ? (double)MathMax(r[i].real_volume, r[i].tick_volume) : 1.0;
      num += tp * w;
      den += w;
     }
   return den > 0 ? num / den : 0.0;
  }

//+------------------------------------------------------------------+
//| Sinal: +1 compra, -1 venda, 0 nada. Preenche stopPts.             |
//+------------------------------------------------------------------+
int ComputeSignal(double &stopPts, double &atrOut, double &vwapOut)
  {
   MqlRates r[];
   ArraySetAsSeries(r, false);
   int got = CopyRates(_Symbol, InpTF, 0, 400, r);
   if(got < 30)
      return 0;
   int last = got - 2;                           // última barra FECHADA (got-1 está em formação)
   string today = DayKey(r[last].time);
   int startMin = MinutesOf(InpInicio);
   int first = -1;
   for(int i = last; i >= 0; i--)
     {
      if(DayKey(r[i].time) != today || MinuteOfDay(r[i].time) < startMin)
         break;
      first = i;
     }
   if(first < 0 || last - first < InpBarrasAquec || last < 1)
      return 0;
   double atr  = WilderATR(r, last);
   double vwap = SessionVWAP(r, first, last);
   atrOut = atr;
   vwapOut = vwap;
   stopPts = MathMax(InpStopATR * atr, InpStopMinPts);
   double c = r[last].close, pc = r[last - 1].close;
   int side = 0;
   if(c > vwap + InpDevATR * atr && c < pc)
      side = -1;
   else if(c < vwap - InpDevATR * atr && c > pc)
      side = 1;
   if(side == 0 || InpFiltroDia == FILTRO_NENHUM)
      return side;
   double move = c - r[first].open;               // direção do dia desde a abertura da sessão
   int want = (InpFiltroDia == FILTRO_A_FAVOR) ? 1 : -1;
   return (side * move * want > 0) ? side : 0;
  }

//+------------------------------------------------------------------+
bool IsTesterOrDemo()
  {
   if(MQLInfoInteger(MQL_TESTER) || MQLInfoInteger(MQL_OPTIMIZATION))
      return true;
   return (ENUM_ACCOUNT_TRADE_MODE)AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_REAL;
  }

bool BrokerPositionOpen()
  {
   if(!PositionSelect(_Symbol))
      return false;
   return PositionGetInteger(POSITION_MAGIC) == InpMagic;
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
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID), ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double px = g_side > 0 ? bid : ask;
   if(EnviaOrdens() && BrokerPositionOpen())
     {
      if(!g_trade.PositionClose(_Symbol))
        {
         Print("B3AI_SCALPER: falha ao zerar, retcode ", g_trade.ResultRetcode());
         return;                                 // tenta de novo no próximo tick
        }
      if(g_trade.ResultPrice() > 0)
         px = g_trade.ResultPrice();
     }
   RegisterExit(px, reason);
  }

//+------------------------------------------------------------------+
void ManagePosition(const bool newBar)
  {
   if(g_side == 0)
      return;
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID), ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double exitSide = g_side > 0 ? bid : ask;   // preço em que a posição sairia agora

   if(EnviaOrdens())
     {
      if(!BrokerPositionOpen())                  // stop/alvo executados no servidor
        {
         double px = LastExitPriceFromHistory();
         if(px <= 0)
            px = exitSide;
         string why = ((px - g_entry) * g_side >= 0 ? "alvo" : "stop");
         RegisterExit(px, why);
         return;
        }
     }
   else
     {
      if((g_side > 0 && bid <= g_stop) || (g_side < 0 && ask >= g_stop))
        { RegisterExit(exitSide, "stop"); return; }
      if((g_side > 0 && bid >= g_target) || (g_side < 0 && ask <= g_target))
        { RegisterExit(exitSide, "alvo"); return; }
     }

   if(MinuteOfDay(TimeCurrent()) >= MinutesOf(InpZeragem))
     { ClosePosition("fim"); return; }
   if(newBar && TimeCurrent() >= g_openTime + (InpSaidaBarras + 1) * PeriodSeconds(InpTF))
      ClosePosition("tempo");
  }

void TryEntry()
  {
   if(g_side != 0 || g_tradesDia >= InpMaxTradesDia || g_dayR <= InpStopDiarioR)
      return;
   if(InpPerdaMaxDiaBRL > 0 && g_dayBRL <= -InpPerdaMaxDiaBRL)
      return;                                    // limite de perda em R$ do dia atingido
   if(BloqueioFOMC())
      return;                                    // reta final de dia de FOMC: volatilidade dobrada
   int now = MinuteOfDay(TimeCurrent());
   if(now < MinutesOf(InpInicio) || now >= MinutesOf(InpUltimaEntrada))
      return;
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID), ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(bid <= 0 || ask <= 0 || ask - bid > InpSpreadMaxPts)
      return;

   double stopPts = 0, atr = 0, vwap = 0;
   int side = ComputeSignal(stopPts, atr, vwap);
   if(side == 0)
      return;
   stopPts = RoundPts(stopPts);
   // Trava de perda diária vale também para a operação nova: o stop dela precisa caber no que sobra do limite.
   if(InpPerdaMaxDiaBRL > 0 && g_dayBRL - stopPts * ValorPonto() * InpLotes < -InpPerdaMaxDiaBRL)
     {
      PrintFormat("B3AI_SCALPER: sinal ignorado - stop de %.0f pts (R$ %.2f) ultrapassa o limite restante do dia (R$ %.2f).",
                  stopPts, stopPts * ValorPonto() * InpLotes, InpPerdaMaxDiaBRL + g_dayBRL);
      return;
     }
   double tgtPts = RoundPts(stopPts * InpAlvoR);
   double entry = side > 0 ? ask : bid;
   double sl = RoundTick(entry - side * stopPts), tp = RoundTick(entry + side * tgtPts);
   if(InpAlvoNaVWAP)
     {
      tp = RoundTick(vwap);
      if((tp - entry) * side < g_tick)
         return;                                 // já está na VWAP: não há o que capturar
     }

   if(EnviaOrdens())
     {
      bool ok = side > 0 ? g_trade.Buy(InpLotes, _Symbol, 0.0, sl, tp, "B3AI scalper")
                         : g_trade.Sell(InpLotes, _Symbol, 0.0, sl, tp, "B3AI scalper");
      if(!ok || (g_trade.ResultRetcode() != TRADE_RETCODE_DONE && g_trade.ResultRetcode() != TRADE_RETCODE_PLACED))
        {
         Print("B3AI_SCALPER: ordem recusada, retcode ", g_trade.ResultRetcode(), " ", g_trade.ResultRetcodeDescription());
         return;
        }
      if(g_trade.ResultPrice() > 0)
         entry = g_trade.ResultPrice();
     }
   g_side = side;
   g_entry = entry;
   g_stop = sl;
   g_target = tp;
   g_riskPts = stopPts;
   g_openTime = TimeCurrent();
   g_tradesDia++;
   SaveState();
   PrintFormat("B3AI_SCALPER %s: %s %.0f stop %.0f alvo %.0f (ATR %.0f, VWAP %.0f)",
               ModoNome(), (side > 0 ? "COMPRA" : "VENDA"), entry, sl, tp, atr, vwap);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpModo == MODO_DEMO && !IsTesterOrDemo())
     {
      Alert("B3AI_SCALPER: conta REAL detectada com InpModo = DEMO. Para operar nela use InpModo = REAL.");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpModo == MODO_REAL)
     {
      if(InpConfirmacaoReal != CONFIRMACAO_REAL)
        {
         Alert("B3AI_SCALPER: modo REAL exige InpConfirmacaoReal = \"" + CONFIRMACAO_REAL + "\".");
         return INIT_PARAMETERS_INCORRECT;
        }
      if(InpLotes > InpLotesMaxReal)
        {
         Alert("B3AI_SCALPER: InpLotes acima de InpLotesMaxReal. Nada foi enviado.");
         return INIT_PARAMETERS_INCORRECT;
        }
      if(InpPerdaMaxDiaBRL <= 0)
        {
         Alert("B3AI_SCALPER: modo REAL exige InpPerdaMaxDiaBRL > 0.");
         return INIT_PARAMETERS_INCORRECT;
        }
      if(!MQLInfoInteger(MQL_TESTER))
         Alert(StringFormat("B3AI_SCALPER: MODO REAL ATIVO em %s, %.0f lote(s), perda máx. do dia R$ %.2f. "
                            "O backtest NÃO mostrou lucro estatisticamente confiável.", _Symbol, InpLotes, InpPerdaMaxDiaBRL));
     }
   if(EnviaOrdens() && !MQLInfoInteger(MQL_TESTER) &&
      (!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED)))
      Print("B3AI_SCALPER: Algo Trading desligado - nenhuma ordem será aceita até ligar.");
   if(InpAlvoR <= 0 || InpStopATR <= 0 || InpLotes <= 0 || InpATRPeriodo < 1 || MinutesOf(InpInicio) < 0 ||
      MinutesOf(InpUltimaEntrada) < 0 || MinutesOf(InpZeragem) < 0)
     {
      Alert("B3AI_SCALPER: parâmetros inválidos.");
      return INIT_PARAMETERS_INCORRECT;
     }
   g_tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(g_tick <= 0)
      g_tick = 5.0;
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints((ulong)(InpSpreadMaxPts / _Point));
   g_trade.SetTypeFillingBySymbol(_Symbol);
   g_day = DayKey(TimeCurrent());
   LoadState();
   if(EnviaOrdens() && g_side == 0 && BrokerPositionOpen())
      Print("B3AI_SCALPER: há posição deste EA na corretora sem estado salvo; ela não será gerida automaticamente.");
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   SaveState();
   Comment("");
  }

void OnTick()
  {
   string today = DayKey(TimeCurrent());
   if(today != g_day)
     {
      g_day = today;
      g_tradesDia = 0;
      g_dayR = 0.0;
      g_dayBRL = 0.0;
      SaveState();
     }
   datetime bar = iTime(_Symbol, InpTF, 0);
   bool newBar = (bar != g_lastBar);
   if(newBar)
      g_lastBar = bar;

   ManagePosition(newBar);
   if(newBar)
      TryEntry();

   Comment(StringFormat("B3AI SCALPER VWAP | %s | %s\nOperações hoje %d/%d | R do dia %+.2f (pausa em %.1f) | R$ %+.2f\n%s",
                        (InpModo == MODO_PAPER ? "PAPER ONLY" : ModoNome()), EnumToString(InpTF),
                        g_tradesDia, InpMaxTradesDia, g_dayR, InpStopDiarioR, g_dayBRL,
                        g_side == 0 ? "Sem posição" :
                        StringFormat("%s %.0f | stop %.0f | alvo %.0f", (g_side > 0 ? "COMPRADO" : "VENDIDO"), g_entry, g_stop, g_target)));
  }
//+------------------------------------------------------------------+
