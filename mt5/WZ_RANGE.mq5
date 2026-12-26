//+------------------------------------------------------------------+
//| WZ_RANGE.mq5  (v1.00)                                            |
//| Kortsiktig krypto: finn en range på H1, handle bruddet ut av den.|
//|                                                                  |
//| Regler:                                                          |
//| 1. RANGE: prisen har beveget seg lite netto de siste InpBars     |
//|    H1-candlene (effektivitet under InpMaxER), og rangen er minst |
//|    InpMinRangePct høy. High/low låses i InpBars timer.           |
//| 2. ENTRY: prisen går InpBreakPct av rangen utenfor high (long)   |
//|    eller low (short). Én handel per range.                       |
//| 3. INGEN ENTRY: lørdag/søndag (UTC), for høy spread, hopp forbi  |
//|    entry på mer enn InpMaxChasePct av rangen, eller kontovakt.   |
//| 4. STOPP hos megleren: 1 x rangen + InpBreakPct på hver side,    |
//|    altså rett utenfor motsatt kant.                              |
//| 5. UTGANG: stoppen følger beste pris med 2 x stoppavstand.       |
//|    Stenges uansett 2 x InpBars timer etter at rangen utløper.    |
//| 6. LOT: stoppen koster InpRiskPercent av startkapitalen.         |
//|                                                                  |
//| FTMO-vakt: dagsgrensen regnes fra balansen kl. 00:00 CE(S)T, og  |
//| totalgrensen fra InpInitialBalance. Åpent tap teller med.        |
//| Tilstanden ligger i globale variabler, så omstart er trygt.      |
//| Ingen nettkall, ingen DLL, ingen filer. Krever hedging-konto.    |
//+------------------------------------------------------------------+
#property copyright "WZ"
#property description "Range-brudd på H1 for krypto, med fast stopp hos megleren og FTMO-vakt."
#property version   "1.00"
#property strict

#include <Trade/Trade.mqh>

input group "Range og entry"
input int    InpBars          = 48;       // Range-lengde i H1-candler (24-96)
input double InpMaxER         = 0.14;     // Maks effektivitet: netto bevegelse / total bevegelse
input double InpMinRangePct   = 0.4;      // Minste høyde på rangen, % av pris
input double InpBreakPct      = 5.0;      // Entry så langt utenfor rangen, % av rangens høyde
input double InpMaxChasePct   = 10.0;     // Ikke hopp etter hvis prisen er lenger forbi entry enn dette, % av høyden
input bool   InpWeekdaysOnly  = true;     // Ingen nye handler lørdag og søndag (UTC)
input bool   InpAllowLong     = true;     // Handle long
input bool   InpAllowShort    = true;     // Handle short
input bool   InpTrendFilter   = false;    // Ekstra regel: bare i retning av EMA50 på D1

input group "Risiko"
input double InpInitialBalance = 10000;   // Startkapital på kontoen (FTMO 10k = 10000)
input double InpRiskPercent   = 2.0;      // Tap i % av startkapitalen hvis stoppen tas
input double InpTrailMult     = 2.0;      // Trailing: avstand bak beste pris, i antall stoppavstander

input group "FTMO-vakt"
input double InpDailyLossPct  = 4.0;      // Lukk og stopp for dagen ved tap % av startkapital (0 = av)
input double InpMaxLossPct    = 9.0;      // Lukk og stopp helt ved tap % av startkapital (0 = av)
input double InpTargetPct     = 0.0;      // Lukk og stopp når kontoen er opp så mange % (0 = av)
input int    InpServerMinusCET = 1;       // Servertid minus norsk tid i timer (FTMO og Pepperstone = 1)
input bool   InpResetHalt     = false;    // Sett true én gang for å oppheve full stopp

input group "Annet"
input double InpMaxSpreadPct  = 0.15;     // Ingen ny handel ved spread over % av pris (0 = av)
input int    InpSlippagePts   = 5000;     // Maks slippage (points)
input long   InpMagic         = 261228;   // Magic number
input string InpComment       = "WZ_RANGE"; // Kommentar på handlene

CTrade   g_trade;
int      g_ema = INVALID_HANDLE;
bool     g_tester = false;
// range
bool     g_on = false;            // aktiv range som venter på brudd
double   g_hi = 0, g_lo = 0;
datetime g_until = 0;             // rangen utløper
// handel
double   g_risk = 0;              // stoppavstand i pris
double   g_best = 0;
datetime g_exitAt = 0;
// tid og vakt
datetime g_bar = 0, g_nextTry = 0, g_nextFix = 0;
bool     g_halt = false, g_dayHalt = false;
int      g_dayKey = 0;
double   g_dayBal = 0;
string   g_pre = "", g_why = "";

double Bid() { return SymbolInfoDouble(_Symbol, SYMBOL_BID); }
double Ask() { return SymbolInfoDouble(_Symbol, SYMBOL_ASK); }
double GVGet(const string key, const double def) { return GlobalVariableCheck(g_pre + key) ? GlobalVariableGet(g_pre + key) : def; }
void   GVSet(const string key, const double v) { GlobalVariableSet(g_pre + key, v); }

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

void SaveState()
  {
   GVSet("on", g_on ? 1 : 0);
   GVSet("hi", g_hi);
   GVSet("lo", g_lo);
   GVSet("until", (double)g_until);
   GVSet("risk", g_risk);
   GVSet("best", g_best);
   GVSet("exit", (double)g_exitAt);
  }

int OnInit()
  {
   string err = "";
   if(InpBars < 12 || InpBars > 200)                    err = "InpBars må være 12-200.";
   else if(InpMaxER <= 0 || InpMaxER > 1)               err = "InpMaxER må være over 0 og maks 1.";
   else if(InpBreakPct < 0 || InpMaxChasePct <= 0)      err = "InpBreakPct må være 0 eller mer og InpMaxChasePct over 0.";
   else if(InpRiskPercent <= 0 || InpRiskPercent > 5)   err = "InpRiskPercent må være over 0 og maks 5.";
   else if(InpInitialBalance <= 0)                      err = "InpInitialBalance må være over 0.";
   else if(InpTrailMult < 1)                            err = "InpTrailMult må være minst 1.";
   else if(InpDailyLossPct > 0 && InpRiskPercent >= InpDailyLossPct) err = "InpRiskPercent må være lavere enn InpDailyLossPct.";
   else if(AccountInfoInteger(ACCOUNT_MARGIN_MODE) != ACCOUNT_MARGIN_MODE_RETAIL_HEDGING) err = "Kontoen må være en hedging-konto.";
   if(err != "")
     {
      Print("WZ_RANGE: ", err);
      Alert("WZ_RANGE: ", err);
      return(INIT_PARAMETERS_INCORRECT);
     }
   g_tester = (bool)MQLInfoInteger(MQL_TESTER);
   g_trade.SetExpertMagicNumber((ulong)InpMagic);
   g_trade.SetDeviationInPoints(InpSlippagePts);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   if(InpTrendFilter)
     {
      g_ema = iMA(_Symbol, PERIOD_D1, 50, 0, MODE_EMA, PRICE_CLOSE);
      if(g_ema == INVALID_HANDLE) { Print("WZ_RANGE: fikk ikke laget EMA"); return(INIT_FAILED); }
     }

   g_pre = "WZRANGE_" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "_" + _Symbol + "_" + IntegerToString(InpMagic) + "_";
   if(g_tester) GlobalVariablesDeleteAll(g_pre);
   if(InpResetHalt)
     {
      GlobalVariableDel(g_pre + "halt");
      Print("WZ_RANGE: full stopp er opphevet. Sett InpResetHalt tilbake til false.");
     }
   g_on      = GVGet("on", 0) > 0;
   g_hi      = GVGet("hi", 0);
   g_lo      = GVGet("lo", 0);
   g_until   = (datetime)(long)GVGet("until", 0);
   g_risk    = GVGet("risk", 0);
   g_best    = GVGet("best", 0);
   g_exitAt  = (datetime)(long)GVGet("exit", 0);
   g_halt    = GVGet("halt", 0) > 0;
   g_dayKey  = (int)GVGet("day", 0);
   g_dayBal  = GVGet("daybal", 0);
   g_dayHalt = GVGet("dayhalt", 0) > 0;
   g_bar     = (datetime)(long)GVGet("bar", 0);
   double bal = AccountInfoDouble(ACCOUNT_BALANCE);
   // Bare ved første oppstart: senere kan balansen ha vokst eller falt.
   if(g_dayKey == 0 && MathAbs(bal / InpInitialBalance - 1.0) > 0.25)
     {
      string warn = StringFormat("Balansen er %.0f, men InpInitialBalance er %.0f. Sett InpInitialBalance til startkapitalen på kontoen.", bal, InpInitialBalance);
      Print("WZ_RANGE: ", warn);
      Alert("WZ_RANGE: ", warn);
      return(INIT_PARAMETERS_INCORRECT);
     }
   g_nextTry = 0;
   g_nextFix = 0;
   EventSetTimer(2);
   Print("WZ_RANGE v1.00 startet på ", _Symbol, ", risiko ", DoubleToString(InpRiskPercent, 2), " % av ", DoubleToString(InpInitialBalance, 0));
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   if(g_ema != INVALID_HANDLE) IndicatorRelease(g_ema);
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
      if(!ManageOpen())
        {
         UpdateRange();
         TryEntry();
        }
     }
   if(!g_tester) DrawInfo();
  }

//+------------------------------------------------------------------+
//| FTMO-vakt                                                        |
//+------------------------------------------------------------------+
void CheckGuard()
  {
   double bal = AccountInfoDouble(ACCOUNT_BALANCE), eq = AccountInfoDouble(ACCOUNT_EQUITY);
   int day = (int)(((long)TimeCurrent() - InpServerMinusCET * 3600) / 86400);
   if(day != g_dayKey)
     {
      g_dayKey = day;
      g_dayBal = bal;
      g_dayHalt = false;
      GVSet("day", g_dayKey);
      GVSet("daybal", g_dayBal);
      GVSet("dayhalt", 0);
     }
   if(InpDailyLossPct > 0 && !g_dayHalt && eq <= g_dayBal - InpInitialBalance * InpDailyLossPct / 100.0)
     {
      g_dayHalt = true;
      GVSet("dayhalt", 1);
      Notice(StringFormat("dagstap %.1f %%, ingen handel før midnatt norsk tid", InpDailyLossPct));
     }
   if(g_halt) return;
   if(InpMaxLossPct > 0 && eq <= InpInitialBalance * (1.0 - InpMaxLossPct / 100.0))
     {
      g_halt = true;
      Notice(StringFormat("totaltap %.1f %%, stoppet til InpResetHalt = true", InpMaxLossPct));
     }
   else if(InpTargetPct > 0 && eq >= InpInitialBalance * (1.0 + InpTargetPct / 100.0))
     {
      g_halt = true;
      Notice(StringFormat("målet på %.1f %% er nådd, stoppet til InpResetHalt = true", InpTargetPct));
     }
   if(g_halt) GVSet("halt", 1);
  }

void Notice(const string msg)
  {
   Print("WZ_RANGE KONTOVAKT: ", msg);
   if(!g_tester) Alert("WZ_RANGE ", _Symbol, ": ", msg);
  }

//+------------------------------------------------------------------+
//| Åpen handel: trailing, tidsstopp og kontovakt. false = ingen     |
//+------------------------------------------------------------------+
bool ManageOpen()
  {
   bool any = false;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(t == 0 || PositionGetString(POSITION_SYMBOL) != _Symbol || PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
      any = true;
      int    s = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? 1 : -1;
      double sl0 = PositionGetDouble(POSITION_SL), entry = PositionGetDouble(POSITION_PRICE_OPEN);
      double px = s > 0 ? Bid() : Ask();
      if(g_risk <= 0 || g_best <= 0)
        {
         // Mangler lagret tilstand: bygg den fra posisjonen.
         g_risk = sl0 > 0 && s * (entry - sl0) > 0 ? s * (entry - sl0) : entry * 0.03;
         g_best = px;
         g_exitAt = (datetime)PositionGetInteger(POSITION_TIME) + 3 * InpBars * 3600;
         SaveState();
        }
      if(s * (px - g_best) > 0) { g_best = px; GVSet("best", g_best); }
      double stop = entry - s * g_risk;
      double trail = g_best - s * InpTrailMult * g_risk;
      if(s * (trail - stop) > 0) stop = trail;
      if(sl0 > 0 && s * (sl0 - stop) > 0) stop = sl0;
      stop = TickRound(stop);

      bool out = g_halt || g_dayHalt || TimeCurrent() >= g_exitAt || s * (px - stop) <= 0;
      if(TimeCurrent() < g_nextFix) continue;
      if(out)
        {
         if(!g_trade.PositionClose(t) || !TradeDone())
           {
            Print("WZ_RANGE: fikk ikke lukket ", t, " (", g_trade.ResultRetcode(), "), prøver igjen");
            g_nextFix = TimeCurrent() + 5;
           }
         continue;
        }
      // Flytt stoppen hos megleren når den har rykket minst 2 % av stoppavstanden.
      if(sl0 <= 0 || s * (stop - sl0) > 0.02 * g_risk)
         if(!g_trade.PositionModify(t, stop, 0) || !TradeDone())
           {
            Print("WZ_RANGE: fikk ikke flyttet SL på ", t, " (", g_trade.ResultRetcode(), "), EA-en passer nivået selv");
            g_nextFix = TimeCurrent() + 5;
           }
     }
   if(!any && g_risk > 0)
     {
      Print("WZ_RANGE: handelen er lukket. Balanse ", DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2));
      g_risk = 0;
      g_best = 0;
      g_exitAt = 0;
      SaveState();
     }
   return any;
  }

//+------------------------------------------------------------------+
//| Ser etter ny range når en H1-candle har lukket                   |
//+------------------------------------------------------------------+
void UpdateRange()
  {
   if(g_on && TimeCurrent() >= g_until) { g_on = false; SaveState(); }
   datetime bar = iTime(_Symbol, PERIOD_H1, 0);
   if(bar == 0 || bar == g_bar) return;
   if(g_on) { g_bar = bar; GVSet("bar", (double)g_bar); return; }
   MqlRates r[];
   if(CopyRates(_Symbol, PERIOD_H1, 1, InpBars + 1, r) != InpBars + 1) { g_why = "venter på H1-data"; return; }
   g_bar = bar;
   GVSet("bar", (double)g_bar);
   double hi = r[1].high, lo = r[1].low, sum = 0;
   for(int i = 1; i <= InpBars; i++)
     {
      hi = MathMax(hi, r[i].high);
      lo = MathMin(lo, r[i].low);
      sum += MathAbs(r[i].close - r[i - 1].close);
     }
   double c = r[InpBars].close;
   if(sum <= 0 || MathAbs(c - r[0].close) / sum >= InpMaxER) return;
   if((hi - lo) / c * 100.0 < InpMinRangePct || c >= hi || c <= lo) return;
   g_on = true;
   g_hi = hi;
   g_lo = lo;
   g_until = bar + InpBars * 3600;
   SaveState();
   Print("WZ_RANGE: ny range ", DoubleToString(lo, _Digits), " - ", DoubleToString(hi, _Digits), ", gjelder til ", TimeToString(g_until));
  }

void DropRange(const string why)
  {
   g_on = false;
   SaveState();
   Print("WZ_RANGE: brudd uten handel, ", why);
  }

void TryEntry()
  {
   if(g_halt)    { g_why = "full stopp"; return; }
   if(g_dayHalt) { g_why = "dagstap nådd"; return; }
   if(!g_on)     { if(g_why == "") g_why = "ingen range nå"; return; }
   double h = g_hi - g_lo, off = h * InpBreakPct / 100.0;
   double up = g_hi + off, dn = g_lo - off, bid = Bid();
   int s = bid >= up ? 1 : (bid <= dn ? -1 : 0);
   if(s == 0) { g_why = "venter på brudd"; return; }

   if(s * (bid - (s > 0 ? up : dn)) > h * InpMaxChasePct / 100.0) { DropRange("prisen hoppet for langt"); return; }
   if((s > 0 && !InpAllowLong) || (s < 0 && !InpAllowShort))      { DropRange("retningen er slått av"); return; }
   int wd = (int)((((long)TimeCurrent() - (InpServerMinusCET + 1) * 3600) / 86400 + 4) % 7);
   if(InpWeekdaysOnly && (wd == 0 || wd == 6))                    { DropRange("helg"); return; }
   if(InpTrendFilter)
     {
      double e[1];
      if(BarsCalculated(g_ema) < 150 || CopyBuffer(g_ema, 0, 1, 1, e) != 1) { g_why = "venter på D1-data"; return; }
      if(s * (iClose(_Symbol, PERIOD_D1, 1) - e[0]) <= 0)         { DropRange("mot D1-trenden"); return; }
     }
   if(TimeCurrent() < g_nextTry) { g_why = "venter etter avvist ordre"; return; }
   if(InpMaxSpreadPct > 0 && Ask() - bid > bid * InpMaxSpreadPct / 100.0) { g_why = "for høy spread"; return; }

   double px = s > 0 ? Ask() : bid;
   double risk = h + 2.0 * off;
   double sl = TickRound(px - s * risk), loss = 0, margin = 0;
   ENUM_ORDER_TYPE type = s > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   if(sl <= 0 || !OrderCalcProfit(type, _Symbol, 1.0, px, sl, loss) || loss >= 0) { g_why = "kan ikke regne ut risiko"; return; }
   double lot = NormLot(InpInitialBalance * InpRiskPercent / 100.0 / -loss);
   if(lot > 0 && OrderCalcMargin(type, _Symbol, lot, px, margin) && margin > AccountInfoDouble(ACCOUNT_MARGIN_FREE) * 0.9)
     {
      // For lite margin: ta så stor lot som kontoen tåler, aldri større enn risikoen tilsier.
      lot = NormLot(lot * AccountInfoDouble(ACCOUNT_MARGIN_FREE) * 0.9 / margin);
      Print("WZ_RANGE: marginen begrenser lot til ", DoubleToString(lot, 2));
     }
   if(lot <= 0) { DropRange("lot under minstelot"); return; }

   bool ok = s > 0 ? g_trade.Buy(lot, _Symbol, px, sl, 0, InpComment) : g_trade.Sell(lot, _Symbol, px, sl, 0, InpComment);
   if(!ok || !TradeDone())
     {
      Print("WZ_RANGE: ordre avvist (", g_trade.ResultRetcode(), " ", g_trade.ResultRetcodeDescription(), "), prøver igjen om 10 sek");
      g_nextTry = TimeCurrent() + 10;
      return;
     }
   g_on = false;
   g_risk = risk;
   g_best = s > 0 ? Bid() : Ask();
   g_exitAt = g_until + 2 * InpBars * 3600;
   SaveState();
   Print("WZ_RANGE: ", (s > 0 ? "LONG " : "SHORT "), DoubleToString(lot, 2), " lot, SL ", DoubleToString(sl, _Digits));
  }

void DrawInfo()
  {
   double eq = AccountInfoDouble(ACCOUNT_EQUITY);
   string t = "WZ_RANGE v1.00  " + _Symbol + "\n";
   t += StringFormat("Risiko %.2f %% av %.0f\n", InpRiskPercent, InpInitialBalance);
   t += StringFormat("I dag %+.2f %%  (vakt -%.1f)   Totalt %+.2f %%  (vakt -%.1f)\n", (eq - g_dayBal) / InpInitialBalance * 100.0, InpDailyLossPct,
                     (eq / InpInitialBalance - 1.0) * 100.0, InpMaxLossPct);
   if(g_on) t += StringFormat("Range %s - %s, til %s\n", DoubleToString(g_lo, _Digits), DoubleToString(g_hi, _Digits), TimeToString(g_until));
   if(g_why != "") t += "Status: " + g_why + "\n";
   Comment(t);
  }
//+------------------------------------------------------------------+
