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
//|         Em conta REAL o EA se recusa a iniciar.                   |
//|                                                                  |
//| AVISO: no backtest com o Ibovespa (60 pregões) o resultado líquido|
//| NÃO foi estatisticamente diferente de zero. Valide no Strategy    |
//| Tester com ticks reais do WIN antes de qualquer conclusão.        |
//+------------------------------------------------------------------+
#property copyright "B3 AI"
#property version   "1.00"
#property description "Scalper VWAP para WIN - PAPER/DEMO. Nao opera conta real."

#include <Trade\Trade.mqh>

enum ENUM_B3_MODO
  {
   MODO_PAPER = 0,   // PAPER (simulado, sem ordens)
   MODO_DEMO  = 1    // DEMO (ordens só em conta demo/testador)
  };

input group "Modo"
input ENUM_B3_MODO     InpModo            = MODO_PAPER;
input long             InpMagic           = 20261209;
input double           InpLotes           = 1.0;

input group "Sinal"
input ENUM_TIMEFRAMES  InpTF              = PERIOD_M5;
input double           InpDevATR          = 2.5;   // afastamento mínimo da VWAP em ATR
input int              InpATRPeriodo      = 14;
input int              InpBarrasAquec     = 6;     // barras da sessão antes do 1º sinal
input bool             InpVWAPComVolume   = false; // false = TWAP (igual ao backtest)

input group "Saída"
input double           InpStopATR         = 1.5;
input double           InpStopMinPts      = 50;
input double           InpAlvoR           = 1.0;
input int              InpSaidaBarras     = 6;

input group "Risco"
input int              InpMaxTradesDia    = 4;
input double           InpStopDiarioR     = -2.0;
input double           InpSpreadMaxPts    = 20;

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

//+------------------------------------------------------------------+
//| Persistência: sobrevive a reinício do terminal                   |
//+------------------------------------------------------------------+
void SaveState()
  {
   GlobalVariableSet(GV("day"), (double)StringToTime(g_day));
   GlobalVariableSet(GV("trades"), g_tradesDia);
   GlobalVariableSet(GV("dayR"), g_dayR);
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
             (InpModo == MODO_PAPER ? "PAPER" : "DEMO"));
   FileClose(h);
  }

void RegisterExit(const double exitPx, const string reason)
  {
   if(g_side == 0)
      return;
   LogTrade(exitPx, reason);
   if(g_riskPts > 0)
      g_dayR += (exitPx - g_entry) * g_side / g_riskPts;
   PrintFormat("B3AI_SCALPER %s: saída %s a %.0f (%+.0f pts)", (InpModo == MODO_PAPER ? "PAPER" : "DEMO"),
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
   if(c > vwap + InpDevATR * atr && c < pc)
      return -1;
   if(c < vwap - InpDevATR * atr && c > pc)
      return 1;
   return 0;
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
   if(InpModo == MODO_DEMO && BrokerPositionOpen())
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

   if(InpModo == MODO_DEMO)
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
   double tgtPts = RoundPts(stopPts * InpAlvoR);
   double entry = side > 0 ? ask : bid;
   double sl = RoundTick(entry - side * stopPts), tp = RoundTick(entry + side * tgtPts);

   if(InpModo == MODO_DEMO)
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
               (InpModo == MODO_PAPER ? "PAPER" : "DEMO"), (side > 0 ? "COMPRA" : "VENDA"), entry, sl, tp, atr, vwap);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpModo == MODO_DEMO && !IsTesterOrDemo())
     {
      Alert("B3AI_SCALPER: conta REAL detectada. Esta versão só envia ordens em conta DEMO ou no Strategy Tester.");
      return INIT_PARAMETERS_INCORRECT;
     }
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
   if(InpModo == MODO_DEMO && g_side == 0 && BrokerPositionOpen())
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
      SaveState();
     }
   datetime bar = iTime(_Symbol, InpTF, 0);
   bool newBar = (bar != g_lastBar);
   if(newBar)
      g_lastBar = bar;

   ManagePosition(newBar);
   if(newBar)
      TryEntry();

   Comment(StringFormat("B3AI SCALPER VWAP | %s | %s\nOperações hoje %d/%d | R do dia %+.2f (pausa em %.1f)\n%s",
                        (InpModo == MODO_PAPER ? "PAPER ONLY" : "DEMO"), EnumToString(InpTF),
                        g_tradesDia, InpMaxTradesDia, g_dayR, InpStopDiarioR,
                        g_side == 0 ? "Sem posição" :
                        StringFormat("%s %.0f | stop %.0f | alvo %.0f", (g_side > 0 ? "COMPRADO" : "VENDIDO"), g_entry, g_stop, g_target)));
  }
//+------------------------------------------------------------------+
