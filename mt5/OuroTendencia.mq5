//+------------------------------------------------------------------+
//| OuroTendencia.mq5                                                |
//| Segue tendencia no ouro (H1): cruzamento de EMA 9x21.            |
//| Entra no cruzamento, sai quando a tendencia vira.                |
//| TRAVADO EM CONTA DEMO. Leia mt5/LEIAME.md antes de usar.         |
//+------------------------------------------------------------------+
#property copyright "Alipassa"
#property version   "1.00"
#property description "Tendencia no ouro (EMA 9x21, H1). Somente conta DEMO."

#include <Trade/Trade.mqh>

input ENUM_TIMEFRAMES InpTF          = PERIOD_H1; // Tempo grafico
input int             InpFast        = 9;         // EMA rapida
input int             InpSlow        = 21;        // EMA lenta
input int             InpAtrPeriod   = 14;        // Periodo do ATR
input double          InpStopAtr     = 4.0;       // Stop de emergencia (x ATR)
input double          InpRiskPct     = 0.5;       // Risco por operacao (% do saldo, max 1)
input double          InpMaxDDPct    = 10.0;      // Parar se a conta cair X% do topo
input double          InpMaxSpread   = 0.80;      // Spread maximo para entrar (em US$)
input int             InpEntryMin    = 60;        // Minutos para tentar entrar apos o sinal
input ulong           InpMagic       = 90210921;  // Numero magico

CTrade   trade;
int      hFast = INVALID_HANDLE;
int      hSlow = INVALID_HANDLE;
int      hAtr  = INVALID_HANDLE;
int      g_trend = 0;            // +1 alta, -1 baixa (ultima vela FECHADA)
int      g_pending = 0;          // direcao aguardando entrada
datetime g_pendingUntil = 0;
datetime g_lastBar = 0;
datetime g_nextTry = 0;
double   g_atr = 0.0;
double   g_peak = 0.0;
bool     g_halted = false;
string   g_keyPeak = "";
string   g_keyHalt = "";
string   g_status = "";

bool IsTester()
{
   return (MQLInfoInteger(MQL_TESTER) != 0);
}

// Trava: fora do testador, so opera em conta demo.
bool AccountAllowed()
{
   if(IsTester()) return true;
   return (AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO);
}

void SetStatus(string s)
{
   if(s == g_status) return;
   g_status = s;
   Print("OuroTendencia: ", s);
}

// Posicao deste robo: devolve ticket e direcao (0 = nenhuma).
ulong MyPosition(int &dir)
{
   dir = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
      dir = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? 1 : -1;
      return ticket;
   }
   return 0;
}

// Em conta netting, uma posicao alheia no mesmo ativo se misturaria com a nossa.
bool ForeignPositionBlocks()
{
   if(AccountInfoInteger(ACCOUNT_MARGIN_MODE) == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING) return false;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) == _Symbol && (ulong)PositionGetInteger(POSITION_MAGIC) != InpMagic) return true;
   }
   return false;
}

// Le a tendencia e o ATR da ultima vela fechada. false = dados ainda nao prontos.
bool ReadSignal(int &trend, double &atr)
{
   double f[1];
   double s[1];
   double a[1];
   if(BarsCalculated(hFast) < InpSlow * 5 || BarsCalculated(hSlow) < InpSlow * 5 || BarsCalculated(hAtr) < InpAtrPeriod * 2) return false;
   if(CopyBuffer(hFast, 0, 1, 1, f) != 1) return false;
   if(CopyBuffer(hSlow, 0, 1, 1, s) != 1) return false;
   if(CopyBuffer(hAtr, 0, 1, 1, a) != 1) return false;
   if(a[0] <= 0.0) return false;
   trend = (f[0] > s[0]) ? 1 : -1;
   atr = a[0];
   return true;
}

double NormalizePrice(double p)
{
   double ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(ts <= 0.0) ts = _Point;
   return NormalizeDouble(MathRound(p / ts) * ts, _Digits);
}

// Lote para arriscar no maximo InpRiskPct. 0 = nem o lote minimo cabe no risco.
double LotForRisk(int dir, double entry, double sl)
{
   ENUM_ORDER_TYPE type = (dir > 0) ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double loss = 0.0;
   if(!OrderCalcProfit(type, _Symbol, 1.0, entry, sl, loss) || loss >= 0.0) return 0.0;
   double base  = MathMin(AccountInfoDouble(ACCOUNT_BALANCE), AccountInfoDouble(ACCOUNT_EQUITY));
   double money = base * InpRiskPct / 100.0;
   double vmin  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double vmax  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   double step  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   if(step <= 0.0) return 0.0;
   double lot = MathFloor(money / -loss / step + 1e-9) * step;
   if(lot > vmax) lot = vmax;
   if(lot < vmin)
   {
      Print("OuroTendencia: saldo pequeno. O lote minimo arriscaria ", DoubleToString(-loss * vmin, 2),
            " e o limite e ", DoubleToString(money, 2), ". Entrada ignorada.");
      return 0.0;
   }
   double margin = 0.0;
   if(!OrderCalcMargin(type, _Symbol, lot, entry, margin)) return 0.0;
   if(margin > AccountInfoDouble(ACCOUNT_MARGIN_FREE) * 0.9)
   {
      Print("OuroTendencia: margem insuficiente. Entrada ignorada.");
      return 0.0;
   }
   return NormalizeDouble(lot, 8);
}

bool ClosePosition(ulong ticket, string why)
{
   if(TimeCurrent() < g_nextTry) return false;
   g_nextTry = TimeCurrent() + 10;
   bool ok = trade.PositionClose(ticket);
   uint rc = trade.ResultRetcode();
   if(ok && (rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_DONE_PARTIAL))
   {
      g_nextTry = 0;
      Print("OuroTendencia: posicao fechada (", why, ")");
      return true;
   }
   Print("OuroTendencia: falha ao fechar, vou tentar de novo. Codigo ", IntegerToString((long)rc));
   return false;
}

void TryEnter()
{
   if(TimeCurrent() >= g_pendingUntil)
   {
      SetStatus("sinal expirou sem entrada (spread alto ou mercado fechado)");
      g_pending = 0;
      return;
   }
   if(TimeCurrent() < g_nextTry) return;
   MqlTick tk;
   if(!SymbolInfoTick(_Symbol, tk) || tk.ask <= 0.0 || tk.bid <= 0.0) return;
   if(tk.ask - tk.bid > InpMaxSpread)
   {
      SetStatus("aguardando spread baixar");
      return;
   }
   if(ForeignPositionBlocks())
   {
      SetStatus("ja existe outra posicao neste ativo; nao vou misturar");
      return;
   }
   double entry = (g_pending > 0) ? tk.ask : tk.bid;
   double sl = NormalizePrice(entry - g_pending * InpStopAtr * g_atr);
   double lot = LotForRisk(g_pending, entry, sl);
   if(lot <= 0.0)
   {
      g_pending = 0;
      return;
   }
   g_nextTry = TimeCurrent() + 10;
   bool ok = (g_pending > 0) ? trade.Buy(lot, _Symbol, 0.0, sl, 0.0, "OuroTendencia")
                             : trade.Sell(lot, _Symbol, 0.0, sl, 0.0, "OuroTendencia");
   uint rc = trade.ResultRetcode();
   if(ok && (rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_DONE_PARTIAL || rc == TRADE_RETCODE_PLACED))
   {
      SetStatus((g_pending > 0) ? "COMPRA aberta" : "VENDA aberta");
      g_pending = 0;
      g_nextTry = 0;
      return;
   }
   Print("OuroTendencia: ordem recusada, vou tentar de novo. Codigo ", IntegerToString((long)rc));
}

// Freio: grava o topo da conta e trava o robo se a queda passar do limite.
void CheckDrawdown()
{
   double eq = AccountInfoDouble(ACCOUNT_EQUITY);
   if(eq <= 0.0) return;
   if(eq > g_peak)
   {
      g_peak = eq;
      GlobalVariableSet(g_keyPeak, g_peak);
   }
   if(!g_halted && eq <= g_peak * (1.0 - InpMaxDDPct / 100.0))
   {
      g_halted = true;
      g_pending = 0;
      GlobalVariableSet(g_keyHalt, 1.0);
      GlobalVariablesFlush();
      Alert("OuroTendencia PAROU: a conta caiu ", DoubleToString(InpMaxDDPct, 1), "% desde o topo.");
   }
}

void ShowPanel(int dir)
{
   if(IsTester()) return;
   string t = "OuroTendencia (DEMO)\n";
   string tr = "...";
   if(g_trend > 0) tr = "ALTA";
   if(g_trend < 0) tr = "BAIXA";
   string ps = "nenhuma";
   if(dir > 0) ps = "COMPRADO";
   if(dir < 0) ps = "VENDIDO";
   t += "Tendencia: " + tr + "\n";
   t += "Posicao: " + ps + "\n";
   double dd = (g_peak > 0.0) ? (1.0 - AccountInfoDouble(ACCOUNT_EQUITY) / g_peak) * 100.0 : 0.0;
   t += "Queda desde o topo: " + DoubleToString(dd, 2) + "% (limite " + DoubleToString(InpMaxDDPct, 1) + "%)\n";
   if(g_halted) t += "PARADO pelo freio de perda";
   else t += g_status;
   Comment(t);
}

int OnInit()
{
   if(!AccountAllowed())
   {
      Alert("OuroTendencia so funciona em conta DEMO.");
      return INIT_FAILED;
   }
   string sym = _Symbol;
   StringToUpper(sym);
   if(StringFind(sym, "XAU") < 0 && StringFind(sym, "GOLD") < 0)
   {
      Alert("Coloque o OuroTendencia no grafico do ouro (XAUUSD ou GOLD).");
      return INIT_FAILED;
   }
   if(InpFast < 2 || InpSlow <= InpFast || InpAtrPeriod < 2 || InpStopAtr <= 0.0 || InpRiskPct <= 0.0 || InpRiskPct > 1.0
      || InpMaxDDPct <= 0.0 || InpMaxDDPct >= 100.0 || InpMaxSpread <= 0.0 || InpEntryMin < 1)
   {
      Alert("OuroTendencia: parametro invalido (risco maximo: 1%).");
      return INIT_PARAMETERS_INCORRECT;
   }
   hFast = iMA(_Symbol, InpTF, InpFast, 0, MODE_EMA, PRICE_CLOSE);
   hSlow = iMA(_Symbol, InpTF, InpSlow, 0, MODE_EMA, PRICE_CLOSE);
   hAtr  = iATR(_Symbol, InpTF, InpAtrPeriod);
   if(hFast == INVALID_HANDLE || hSlow == INVALID_HANDLE || hAtr == INVALID_HANDLE) return INIT_FAILED;

   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(50);
   trade.SetTypeFillingBySymbol(_Symbol);

   string id = IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "_" + IntegerToString((long)InpMagic);
   g_keyPeak = "OuroT_topo_" + id;
   g_keyHalt = "OuroT_parado_" + id;
   g_peak = AccountInfoDouble(ACCOUNT_EQUITY);
   g_halted = false;
   if(!IsTester())
   {
      if(GlobalVariableCheck(g_keyPeak)) g_peak = MathMax(g_peak, GlobalVariableGet(g_keyPeak));
      if(GlobalVariableCheck(g_keyHalt)) g_halted = (GlobalVariableGet(g_keyHalt) > 0.0);
   }
   // Com posicao aberta, parte da direcao dela: um cruzamento ocorrido com o
   // terminal desligado e percebido no primeiro tick. Sem posicao, espera o proximo.
   int dir = 0;
   MyPosition(dir);
   g_trend = dir;
   g_pending = 0;
   g_pendingUntil = 0;
   g_lastBar = 0;
   g_nextTry = 0;
   g_status = "";
   SetStatus("ligado, aguardando cruzamento");
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   if(hFast != INVALID_HANDLE) IndicatorRelease(hFast);
   if(hSlow != INVALID_HANDLE) IndicatorRelease(hSlow);
   if(hAtr != INVALID_HANDLE) IndicatorRelease(hAtr);
   Comment("");
}

void OnTick()
{
   if(!AccountAllowed()) return;
   CheckDrawdown();

   datetime bar = iTime(_Symbol, InpTF, 0);
   if(bar > 0 && bar != g_lastBar)
   {
      int t = 0;
      double a = 0.0;
      if(ReadSignal(t, a))
      {
         g_lastBar = bar;
         g_atr = a;
         if(g_trend != 0 && t != g_trend)
         {
            g_pending = t;
            g_pendingUntil = TimeCurrent() + InpEntryMin * 60;
         }
         g_trend = t;
      }
   }

   int dir = 0;
   ulong ticket = MyPosition(dir);
   if(ticket != 0)
   {
      if(g_halted)
      {
         if(ClosePosition(ticket, "freio de perda")) ticket = 0;
      }
      else if(g_trend != 0 && dir != g_trend)
      {
         if(ClosePosition(ticket, "tendencia virou")) ticket = 0;
      }
      else g_pending = 0;
   }
   if(ticket == 0)
   {
      dir = 0;
      if(!g_halted && g_pending != 0)
      {
         TryEnter();
         MyPosition(dir);
      }
   }
   ShowPanel(dir);
}
//+------------------------------------------------------------------+
