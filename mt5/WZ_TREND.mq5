//+------------------------------------------------------------------+
//| WZ_TREND.mq5  (v1.00)                                            |
//| Trendfølger for krypto (BTCUSD og ETHUSD, ett chart per symbol). |
//|                                                                  |
//| 1. Én gang per serverdag: lukket D1-candle over EMA = long,      |
//|    under EMA = short (hvis InpAllowShort).                       |
//| 2. Snur signalet, lukkes handelen og en ny åpnes andre veien.    |
//| 3. Fast stopp hos megleren: InpStopATR x ATR(20) på D1.          |
//|    Etter stopp ventes det til signalet har snudd.                |
//| 4. Lot regnes ut slik at stoppen koster InpRiskPercent av        |
//|    balansen.                                                     |
//| 5. Kontovakt: fall fra høyeste balanse på InpMaxDDPct lukker     |
//|    handelen og stopper EA-en til InpResetHalt settes til true.   |
//|                                                                  |
//| Tilstanden ligger i globale variabler, så omstart er trygt.      |
//| Ingen nettkall, ingen DLL, ingen filer. Krever hedging-konto.    |
//+------------------------------------------------------------------+
#property copyright "WZ"
#property description "Trendfølger for krypto: D1-close mot EMA, fast ATR-stopp hos megleren, lot fra risiko i prosent."
#property version   "1.00"
#property strict

#include <Trade/Trade.mqh>

input group "Signal"
input int    InpEMA          = 50;        // EMA-lengde på D1
input bool   InpAllowShort   = true;      // Handle også short

input group "Risiko"
input double InpRiskPercent  = 1.0;       // Tap i % av balansen hvis stoppen tas
input double InpStopATR      = 3.0;       // Stopp i antall ATR(20) på D1
input double InpMaxDDPct     = 20.0;      // Lukk og stopp helt ved fall fra toppen % (0 = av)
input bool   InpResetHalt    = false;     // Sett true én gang for å oppheve full stopp

input group "Annet"
input double InpMaxSpreadPct = 0.25;      // Ingen ny handel ved spread over % av pris (0 = av)
input int    InpSlippagePts  = 1000;      // Maks slippage (points)
input long   InpMagic        = 261227;    // Magic number
input string InpComment      = "WZ_TREND"; // Kommentar på handlene

CTrade   g_trade;
int      g_ema = INVALID_HANDLE, g_atr = INVALID_HANDLE;
bool     g_tester = false, g_halt = false;
double   g_peak = 0;
int      g_used = 0;          // retningen det alt er tatt handel på (1/-1), nullstilles når signalet snur
int      g_signal = 0;        // siste signal (1/-1, 0 = ukjent)
double   g_atrVal = 0, g_emaVal = 0;
datetime g_bar = 0;           // D1-candlen signalet er regnet på
datetime g_nextTry = 0;
string   g_pre = "", g_why = "";

double Bid() { return SymbolInfoDouble(_Symbol, SYMBOL_BID); }
double Ask() { return SymbolInfoDouble(_Symbol, SYMBOL_ASK); }
double GVGet(const string name, const double def) { return GlobalVariableCheck(name) ? GlobalVariableGet(name) : def; }

double TickRound(const double price)
  {
   double ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(ts <= 0) ts = _Point;
   return NormalizeDouble(MathRound(price / ts) * ts, _Digits);
  }

// Runder ned til lotsteg. 0 = under minste lot.
double NormLot(const double lots)
  {
   double mn = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double mx = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   double st = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   if(st <= 0) return 0;
   double v = MathFloor(MathMin(lots, mx) / st + 1e-7) * st;
   if(v < mn - 1e-9) return 0;
   return NormalizeDouble(v, 8);
  }

bool TradeDone()
  {
   uint rc = g_trade.ResultRetcode();
   return rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_DONE_PARTIAL || rc == TRADE_RETCODE_PLACED;
  }

int OnInit()
  {
   string err = "";
   if(InpEMA < 2)                                        err = "InpEMA må være minst 2.";
   else if(InpRiskPercent <= 0 || InpRiskPercent > 5)    err = "InpRiskPercent må være over 0 og maks 5.";
   else if(InpStopATR <= 0)                              err = "InpStopATR må være over 0. EA-en handler ikke uten stopp.";
   else if(AccountInfoInteger(ACCOUNT_MARGIN_MODE) != ACCOUNT_MARGIN_MODE_RETAIL_HEDGING) err = "Kontoen må være en hedging-konto.";
   if(err != "")
     {
      Print("WZ_TREND: ", err);
      Alert("WZ_TREND: ", err);
      return(INIT_PARAMETERS_INCORRECT);
     }
   g_tester = (bool)MQLInfoInteger(MQL_TESTER);
   g_trade.SetExpertMagicNumber((ulong)InpMagic);
   g_trade.SetDeviationInPoints(InpSlippagePts);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   g_ema = iMA(_Symbol, PERIOD_D1, InpEMA, 0, MODE_EMA, PRICE_CLOSE);
   g_atr = iATR(_Symbol, PERIOD_D1, 20);
   if(g_ema == INVALID_HANDLE || g_atr == INVALID_HANDLE) { Print("WZ_TREND: fikk ikke laget EMA/ATR"); return(INIT_FAILED); }

   g_pre = "WZTREND_" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "_" + _Symbol + "_" + IntegerToString(InpMagic) + "_";
   if(g_tester) GlobalVariablesDeleteAll(g_pre);
   if(InpResetHalt)
     {
      GlobalVariableDel(g_pre + "halt");
      GlobalVariableDel(g_pre + "peak");
      Print("WZ_TREND: full stopp er opphevet, toppen regnes på nytt. Sett InpResetHalt tilbake til false.");
     }
   g_halt = GVGet(g_pre + "halt", 0) > 0;
   g_peak = GVGet(g_pre + "peak", AccountInfoDouble(ACCOUNT_BALANCE));
   g_used = (int)GVGet(g_pre + "used", 0);
   g_signal = 0;
   g_bar = 0;
   g_nextTry = 0;
   EventSetTimer(5);
   Print("WZ_TREND v1.00 startet på ", _Symbol, ", EMA ", InpEMA, ", risiko ", DoubleToString(InpRiskPercent, 2), " %");
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   if(g_ema != INVALID_HANDLE) IndicatorRelease(g_ema);
   if(g_atr != INVALID_HANDLE) IndicatorRelease(g_atr);
   Comment("");
  }

void OnTick()  { Run(); }
void OnTimer() { if(!g_tester) Run(); }

void Run()
  {
   if(Bid() <= 0 || Ask() <= 0) return;
   g_why = "";
   if(!MQLInfoInteger(MQL_TRADE_ALLOWED) || !TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)) g_why = "Algo Trading er av";
   else
     {
      CheckGuard();
      if(UpdateSignal()) Manage();
     }
   if(!g_tester) DrawInfo();
  }

void CheckGuard()
  {
   double bal = AccountInfoDouble(ACCOUNT_BALANCE);
   if(bal > g_peak) { g_peak = bal; GlobalVariableSet(g_pre + "peak", g_peak); }
   if(InpMaxDDPct <= 0 || g_halt) return;
   if(AccountInfoDouble(ACCOUNT_EQUITY) > g_peak * (1.0 - InpMaxDDPct / 100.0)) return;
   g_halt = true;
   GlobalVariableSet(g_pre + "halt", 1);
   string msg = StringFormat("fall %.1f %% fra toppen, stoppet til InpResetHalt = true", InpMaxDDPct);
   Print("WZ_TREND KONTOVAKT: ", msg);
   if(!g_tester) Alert("WZ_TREND ", _Symbol, ": ", msg);
  }

// Regner signalet på nytt når en ny D1-candle har startet. false = mangler data.
bool UpdateSignal()
  {
   datetime bar = iTime(_Symbol, PERIOD_D1, 0);
   if(bar == 0) { g_why = "venter på D1-data"; return false; }
   if(bar == g_bar && g_signal != 0) return true;
   double e[1], a[1];
   double cl = iClose(_Symbol, PERIOD_D1, 1);
   if(cl <= 0 || BarsCalculated(g_ema) < InpEMA * 3 || BarsCalculated(g_atr) < 30 ||
      CopyBuffer(g_ema, 0, 1, 1, e) != 1 || CopyBuffer(g_atr, 0, 1, 1, a) != 1 || a[0] <= 0)
     { g_why = "venter på D1-data"; return false; }
   g_bar = bar;
   g_emaVal = e[0];
   g_atrVal = a[0];
   g_signal = cl > e[0] ? 1 : -1;
   if(g_used != 0 && g_used != g_signal) { g_used = 0; GlobalVariableSet(g_pre + "used", 0); }
   return true;
  }

void Manage()
  {
   int open = 0;
   bool stuck = false;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(t == 0 || PositionGetString(POSITION_SYMBOL) != _Symbol || PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
      int dir = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? 1 : -1;
      if(!g_halt && dir == g_signal) { open++; continue; }
      if(TimeCurrent() < g_nextTry) { stuck = true; continue; }
      if(!g_trade.PositionClose(t) || !TradeDone())
        {
         Print("WZ_TREND: fikk ikke lukket ", t, " (", g_trade.ResultRetcode(), "), prøver igjen");
         g_nextTry = TimeCurrent() + 10;
         stuck = true;
        }
     }
   if(open > 0)
     {
      if(g_used != g_signal) { g_used = g_signal; GlobalVariableSet(g_pre + "used", g_used); }
      return;
     }
   if(stuck) return;
   if(g_halt)                            { g_why = "full stopp (InpMaxDDPct)"; return; }
   if(g_used == g_signal)                { g_why = "stoppet ut, venter til signalet snur"; return; }
   if(g_signal < 0 && !InpAllowShort)    { g_why = "under EMA, short er av"; return; }
   if(TimeCurrent() < g_nextTry)         { g_why = "venter etter avvist ordre"; return; }
   if(InpMaxSpreadPct > 0 && Ask() - Bid() > Bid() * InpMaxSpreadPct / 100.0) { g_why = "for høy spread"; return; }
   Open(g_signal);
  }

void Open(const int dir)
  {
   double px = dir > 0 ? Ask() : Bid();
   double sl = TickRound(px - dir * InpStopATR * g_atrVal);
   if(sl <= 0) { g_why = "stoppen er større enn prisen"; return; }
   ENUM_ORDER_TYPE type = dir > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double loss = 0, margin = 0;
   if(!OrderCalcProfit(type, _Symbol, 1.0, px, sl, loss) || loss >= 0) { g_why = "kan ikke regne ut risiko"; return; }
   double lot = NormLot(AccountInfoDouble(ACCOUNT_BALANCE) * InpRiskPercent / 100.0 / -loss);
   if(lot <= 0) { g_why = "lot under minstelot, øk risikoen"; return; }
   if(!OrderCalcMargin(type, _Symbol, lot, px, margin) || margin > AccountInfoDouble(ACCOUNT_MARGIN_FREE) * 0.8)
     { g_why = "for lite margin"; return; }
   bool ok = dir > 0 ? g_trade.Buy(lot, _Symbol, px, sl, 0, InpComment) : g_trade.Sell(lot, _Symbol, px, sl, 0, InpComment);
   if(!ok || !TradeDone())
     {
      Print("WZ_TREND: ordre avvist (", g_trade.ResultRetcode(), " ", g_trade.ResultRetcodeDescription(), "), prøver igjen om 1 min");
      g_nextTry = TimeCurrent() + 60;
      return;
     }
   g_used = dir;
   GlobalVariableSet(g_pre + "used", g_used);
   Print("WZ_TREND: ", (dir > 0 ? "LONG " : "SHORT "), DoubleToString(lot, 2), " lot, SL ", DoubleToString(sl, _Digits));
  }

void DrawInfo()
  {
   string t = "WZ_TREND v1.00  " + _Symbol + "\n";
   if(g_signal != 0)
      t += StringFormat("Signal: %s (EMA%d %s, ATR %s)\n", g_signal > 0 ? "LONG" : "SHORT", InpEMA,
           DoubleToString(g_emaVal, _Digits), DoubleToString(g_atrVal, _Digits));
   t += StringFormat("Risiko %.2f %%, stopp %.1f x ATR\n", InpRiskPercent, InpStopATR);
   if(g_why != "") t += "Ingen ny handel: " + g_why + "\n";
   Comment(t);
  }
//+------------------------------------------------------------------+
