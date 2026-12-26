//+------------------------------------------------------------------+
//| WZ_DCA.mq5  (v3.10)                                              |
//| Ombygget fra SimpleDCA_EA_v7 av Robin Heder (RobinRobot).        |
//|                                                                  |
//| Slik handler den (long, short er speilvendt):                    |
//| 1. Første ordre åpner en runde. Steget mellom ordrene er         |
//|    InpStepATR x ATR på InpSignalTF, og låses for hele runden.    |
//| 2. Påfyll nr. k ligger k steg under første ordre, maks           |
//|    InpMaxDCAOrders påfyll. Alle har felles utgang.               |
//| 3. Én fast stopp for hele runden, InpSLSteps steg bak siste      |
//|    påfyll. Den ligger hos megleren og flyttes aldri lenger unna. |
//| 4. Lot regnes ut slik at full trapp + stopp = InpRiskPercent av  |
//|    startkapitalen. Er kontoen for liten til alle ordrene, brukes |
//|    færre påfyll i stedet for større risiko.                      |
//| 5. Utgang: fast TP, trailing fra TP, eller bare trailing.        |
//|    Trailing låser alltid minst InpLockPct over snittprisen.      |
//| 6. FTMO-vakt: dagsgrensen regnes fra balansen kl. 00:00 CE(S)T,  |
//|    mål og totalgrense fra startkapitalen. Åpent tap teller med.  |
//| 7. Runden huskes i globale variabler, så omstart, ny kompilering |
//|    og endrede innstillinger verken lukker eller glemmer trades.  |
//|                                                                  |
//| Ingen nettkall, ingen DLL, ingen filer. Krever hedging-konto.    |
//+------------------------------------------------------------------+
#property copyright "Basert på SimpleDCA av Robin Heder, ombygget for William"
#property description "DCA med fast stopp hos megleren, maks antall ordre og lot fra risiko i prosent."
#property version   "3.10"
#property strict

#include <Trade/Trade.mqh>

enum ENUM_DIRECTION
  {
   DIR_LONG_ONLY,    // Bare long
   DIR_SHORT_ONLY,   // Bare short
   DIR_BOTH          // Begge
  };

enum ENUM_SIZE_MODE
  {
   SIZE_RISK,        // Risiko i % av startkapitalen
   SIZE_FIXED        // Fast lot (InpBaseLotSize)
  };

enum ENUM_EXIT_MODE
  {
   EXIT_TP,          // Fast TP
   EXIT_TP_TRAIL,    // Trailing fra TP-nivået
   EXIT_TRAIL        // Bare trailing, ingen TP
  };

input group "Retning"
input ENUM_DIRECTION  InpDirection        = DIR_BOTH;      // Retning
input int             InpTrendEMA         = 50;            // Ny runde bare på riktig side av EMA (0 = av)
input ENUM_TIMEFRAMES InpTrendTF          = PERIOD_D1;     // Tidsramme for EMA-en

input group "Størrelse"
input double          InpInitialBalance   = 0;             // Startkapital (0 = balansen når EA-en settes i gang)
input ENUM_SIZE_MODE  InpSizeMode         = SIZE_RISK;     // Hvordan lot bestemmes
input double          InpRiskPercent      = 4.4;           // Tap i % av startkapitalen hvis hele trappen stoppes ut
input double          InpBaseLotSize      = 0.02;          // Fast lot på første ordre (bare ved fast lot)
input double          InpLotScaleMult     = 1.0;           // Lot-faktor per påfyll (1 = like store, maks 2)

input group "DCA-trapp"
input ENUM_TIMEFRAMES InpSignalTF         = PERIOD_M5;     // Tidsramme for ATR, sprett og range (chartet er likegyldig)
input int             InpMaxDCAOrders     = 2;             // Maks påfyll per runde (0 = ingen)
input double          InpStepATR          = 3.0;           // Steg mellom ordrene i antall ATR(100)
input double          InpMinStepPct       = 0.3;           // Minste steg, % av pris
input double          InpSLSteps          = 1.0;           // Stoppen ligger så mange steg bak siste påfyll
input int             InpCooldownMin      = 5;             // Minst så mange minutter mellom påfyll

input group "Smarte triks"
input bool            InpWaitBounce       = false;         // Påfyll først når en candle har lukket i vår retning
input double          InpMaxER            = 0.0;           // Ny runde bare når markedet ranger: effektivitet siste døgn under (0 = av)
input bool            InpBEWhenFull       = false;         // Full trapp: gå ut så snart runden er i null pluss kostnader
input int             InpMaxHours         = 0;             // Lukk runden etter så mange timer (0 = av)

input group "Utgang"
input ENUM_EXIT_MODE  InpExitMode         = EXIT_TRAIL;    // Type utgang
input double          InpTPSteps          = 1.0;           // TP / trailing-start i antall steg over snittprisen
input double          InpTrailSteps       = 3.0;           // Trailing-avstand fra beste pris i antall steg
input double          InpLockPct          = 0.15;          // Trailing og break-even låser minst så mye over snitt (%), dekker kostnader

input group "Sperrer"
input int             InpPauseAfterLossMin= 60;            // Pause etter tapsrunde (minutter)
input double          InpDailyLossPct     = 4.5;           // Lukk og stopp for dagen ved tap % av startkapital (0 = av)
input double          InpMaxLossPct       = 9.5;           // Lukk og stopp helt ved tap % av startkapital (0 = av)
input double          InpTargetPct        = 10.0;          // Lukk og stopp når kontoen er opp så mange % (0 = av)
input int             InpServerMinusCET   = 1;             // Servertid minus norsk tid i timer (FTMO og Pepperstone = 1)
input bool            InpResetHalt        = false;         // Sett true én gang for nytt forsøk: opphever stoppen, startkapital = balansen nå
input double          InpMaxSpreadPct     = 0.25;          // Ingen nye ordre ved spread over % av pris (0 = av)
input int             InpMaxRounds        = 0;             // Maks runder siden oppstart (0 = ubegrenset)

input group "Annet"
input bool            InpCloseOnRemove    = false;         // Lukk alt når EA-en fjernes fra charten
input int             InpSlippagePts      = 1000;          // Maks slippage (points)
input long            InpMagic            = 261226;        // Magic number (eget tall per EA/chart)
input string          InpComment          = "WZ_DCA";      // Kommentar på handlene

//--- én runde per retning: 0 = long, 1 = short
struct RoundState
  {
   int      placed;      // antall ordre lagt i runden (0 = ingen runde)
   double   first;       // pris på første ordre
   double   firstLot;    // lot på første ordre
   double   step;        // steg i % av første ordre, låst for runden
   int      maxAdd;      // maks påfyll i denne runden
   double   best;        // beste pris siden trailing startet (0 = ikke startet)
   datetime started;     // når runden startet
   datetime lastOrder;   // siste ordre
   datetime pauseUntil;  // ingen ny runde før dette
   bool     closing;     // alt skal lukkes, prøv til det er tomt
   datetime flatSince;   // når runden ble sett tom
  };

struct Stats
  {
   int      count;
   double   volume;
   double   avg;
   double   first;       // eldste åpne posisjon
   double   firstLot;
   datetime firstTime;
   datetime lastTime;
   double   tightSL;     // strammeste SL som ligger hos megleren (0 = ingen)
   double   profit;
  };

RoundState g_r[2];
CTrade     g_trade;
int        g_ema = INVALID_HANDLE;
bool       g_tester = false;
bool       g_halt = false;           // full stopp (totaltap eller mål)
int        g_dayKey = 0;             // serverdag for dagsgrensen
string     g_note = "";              // vises på charten når margin begrenser lot
double     g_base = 0;               // startkapital som risiko, mål og tapsgrenser regnes av
double     g_dayBase = 0;            // balanse kl. 00:00 norsk tid
bool       g_dayHalt = false;
int        g_rounds = 0, g_wins = 0;
double     g_sumPL = 0;
datetime   g_nextTry[2];             // vent etter avvist ordre
datetime   g_nextFix[2];             // vent etter avvist SL/TP-endring
datetime   g_nextClose[2];
string     g_why = "";               // hvorfor ingen ny runde (vises på charten)
string     g_pre = "";
datetime   g_bar = 0;                // InpSignalTF-candlen tallene under gjelder
double     g_atr = 0, g_er = 1;      // ATR(100) i pris, effektivitet siste døgn
int        g_candle = 0;             // retning på siste lukkede candle

//+------------------------------------------------------------------+
//| Hjelpere                                                         |
//+------------------------------------------------------------------+
int    Sign(const int d)   { return d == 0 ? 1 : -1; }
string Name(const int d)   { return d == 0 ? "LONG" : "SHORT"; }
double Bid()               { return SymbolInfoDouble(_Symbol, SYMBOL_BID); }
double Ask()               { return SymbolInfoDouble(_Symbol, SYMBOL_ASK); }
double EntryPrice(const int d) { return d == 0 ? Ask() : Bid(); }
double ExitPrice(const int d)  { return d == 0 ? Bid() : Ask(); }
bool   Enabled(const int d)
  { return InpDirection == DIR_BOTH || (d == 0 && InpDirection == DIR_LONG_ONLY) || (d == 1 && InpDirection == DIR_SHORT_ONLY); }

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

double StepLot(const double firstLot, const int k) { return NormLot(firstLot * MathPow(InpLotScaleMult, k)); }
double RungPrice(const int d, const double first, const double step, const int k) { return first * (1.0 - Sign(d) * k * step / 100.0); }
double HardStop(const int d, const double first, const double step)
  { return TickRound(first * (1.0 - Sign(d) * step * (InpMaxDCAOrders + InpSLSteps) / 100.0)); }

string GV(const int d, const string key) { return g_pre + (d == 0 ? "L_" : "S_") + key; }
double GVGet(const string name, const double def) { return GlobalVariableCheck(name) ? GlobalVariableGet(name) : def; }

void SaveRound(const int d)
  {
   GlobalVariableSet(GV(d, "placed"), g_r[d].placed);
   GlobalVariableSet(GV(d, "first"), g_r[d].first);
   GlobalVariableSet(GV(d, "lot"), g_r[d].firstLot);
   GlobalVariableSet(GV(d, "step"), g_r[d].step);
   GlobalVariableSet(GV(d, "maxadd"), g_r[d].maxAdd);
   GlobalVariableSet(GV(d, "best"), g_r[d].best);
   GlobalVariableSet(GV(d, "started"), (double)g_r[d].started);
   GlobalVariableSet(GV(d, "last"), (double)g_r[d].lastOrder);
   GlobalVariableSet(GV(d, "pause"), (double)g_r[d].pauseUntil);
   GlobalVariableSet(GV(d, "closing"), g_r[d].closing ? 1 : 0);
  }

void LoadRound(const int d)
  {
   g_r[d].placed     = (int)GVGet(GV(d, "placed"), 0);
   g_r[d].first      = GVGet(GV(d, "first"), 0);
   g_r[d].firstLot   = GVGet(GV(d, "lot"), 0);
   g_r[d].step       = GVGet(GV(d, "step"), 0);
   g_r[d].maxAdd     = (int)GVGet(GV(d, "maxadd"), 0);
   g_r[d].best       = GVGet(GV(d, "best"), 0);
   g_r[d].started    = (datetime)(long)GVGet(GV(d, "started"), 0);
   g_r[d].lastOrder  = (datetime)(long)GVGet(GV(d, "last"), 0);
   g_r[d].pauseUntil = (datetime)(long)GVGet(GV(d, "pause"), 0);
   g_r[d].closing    = GVGet(GV(d, "closing"), 0) > 0;
   g_r[d].flatSince  = 0;
  }

void ClearRound(const int d)
  {
   g_r[d].placed = 0;
   g_r[d].first = 0;
   g_r[d].firstLot = 0;
   g_r[d].step = 0;
   g_r[d].maxAdd = 0;
   g_r[d].best = 0;
   g_r[d].started = 0;
   g_r[d].lastOrder = 0;
   g_r[d].closing = false;
   g_r[d].flatSince = 0;
  }

// Velger posisjon i hvis den tilhører denne EA-en i retning d.
bool PickPosition(const int i, const int d, ulong &ticket)
  {
   ticket = PositionGetTicket(i);
   if(ticket == 0) return false;
   if(PositionGetString(POSITION_SYMBOL) != _Symbol) return false;
   if(PositionGetInteger(POSITION_MAGIC) != InpMagic) return false;
   return PositionGetInteger(POSITION_TYPE) == (d == 0 ? POSITION_TYPE_BUY : POSITION_TYPE_SELL);
  }

void ReadStats(const int d, Stats &s)
  {
   s.count = 0; s.volume = 0; s.avg = 0; s.first = 0; s.firstLot = 0;
   s.firstTime = 0; s.lastTime = 0; s.tightSL = 0; s.profit = 0;
   double cost = 0;
   ulong firstTicket = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = 0;
      if(!PickPosition(i, d, t)) continue;
      double vol = PositionGetDouble(POSITION_VOLUME);
      double open = PositionGetDouble(POSITION_PRICE_OPEN);
      double sl = PositionGetDouble(POSITION_SL);
      datetime tm = (datetime)PositionGetInteger(POSITION_TIME);
      s.count++;
      s.volume += vol;
      cost += vol * open;
      s.profit += PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
      if(firstTicket == 0 || t < firstTicket) { firstTicket = t; s.first = open; s.firstLot = vol; s.firstTime = tm; }
      if(tm > s.lastTime) s.lastTime = tm;
      if(sl > 0 && (s.tightSL == 0 || Sign(d) * (sl - s.tightSL) > 0)) s.tightSL = sl;
     }
   if(s.volume > 0) s.avg = cost / s.volume;
  }

// Tap (positivt tall, kontovaluta) hvis hele trappen fylles og stoppen tas.
double LadderLoss(const int d, const double first, const double step, const double firstLot, const int adds, double &margin)
  {
   double stop = HardStop(d, first, step), sum = 0;
   ENUM_ORDER_TYPE type = d == 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   margin = 0;
   for(int k = 0; k <= adds; k++)
     {
      double lot = StepLot(firstLot, k), pl = 0, m = 0;
      if(lot <= 0) continue;
      double p = RungPrice(d, first, step, k);
      if(!OrderCalcProfit(type, _Symbol, lot, p, stop, pl)) return -1;
      if(!OrderCalcMargin(type, _Symbol, lot, p, m)) return -1;
      sum -= pl;
      margin += m;
     }
   return sum;
  }

// Risiko for en ny runde i kontovaluta. Aldri mer enn det som er igjen til dags- og totalgrensen.
double RiskMoney()
  {
   double full = g_base * InpRiskPercent / 100.0, risk = full, eq = AccountInfoDouble(ACCOUNT_EQUITY);
   if(InpDailyLossPct > 0) risk = MathMin(risk, 0.97 * (eq - g_dayBase + g_base * InpDailyLossPct / 100.0));
   if(risk < 0.25 * full) { g_why = "nesten ved dagsgrensen, venter til neste dag"; return 0; }
   if(InpMaxLossPct > 0)   risk = MathMin(risk, 0.97 * (eq - g_base * (1.0 - InpMaxLossPct / 100.0)));
   if(risk <= 0) g_why = "ved totalgrensen";
   return risk;
  }

// Lot på første ordre og antall påfyll kontoen har råd til. 0 = ikke handle (g_why sier hvorfor).
double FirstLot(const int d, const double price, const double step, int &adds)
  {
   ENUM_ORDER_TYPE type = d == 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double stop = HardStop(d, price, step), free = AccountInfoDouble(ACCOUNT_MARGIN_FREE) * 0.8;
   double risk = RiskMoney();
   g_note = "";
   if(InpSizeMode == SIZE_RISK && risk <= 0) return 0;
   for(adds = InpMaxDCAOrders; adds >= 0; adds--)
     {
      double lot = NormLot(InpBaseLotSize), margin = 0;
      if(InpSizeMode == SIZE_RISK)
        {
         double unit = 0;
         for(int k = 0; k <= adds; k++)
           {
            double pl = 0;
            if(!OrderCalcProfit(type, _Symbol, 1.0, RungPrice(d, price, step, k), stop, pl)) { g_why = "kan ikke regne ut risiko"; return 0; }
            unit -= pl * MathPow(InpLotScaleMult, k);
           }
         if(unit <= 0) { g_why = "kan ikke regne ut risiko"; return 0; }
         lot = NormLot(risk / unit);
        }
      if(lot <= 0) continue;
      double loss = LadderLoss(d, price, step, lot, adds, margin);
      if(loss < 0) { g_why = "kan ikke regne ut risiko"; return 0; }
      if(margin > free && margin > 0)
        {
         // For lite margin: mindre lot, aldri større risiko.
         double want = lot;
         lot = NormLot(lot * free / margin);
         if(lot <= 0) continue;
         g_note = StringFormat("Marginen er for liten: %.2f lot i stedet for %.2f. Risikoen blir lavere enn valgt.", lot, want);
         Print("WZ_DCA: ", g_note);
        }
      return lot;
     }
   g_why = "kontoen er for liten til minstelot med denne risikoen";
   return 0;
  }

bool TradeDone()
  {
   uint rc = g_trade.ResultRetcode();
   return rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_DONE_PARTIAL || rc == TRADE_RETCODE_PLACED;
  }

//+------------------------------------------------------------------+
//| Oppstart og avslutning                                           |
//+------------------------------------------------------------------+
int OnInit()
  {
   string err = "";
   if(InpSLSteps <= 0)                                err = "InpSLSteps må være over 0. EA-en handler ikke uten stopp.";
   else if(InpMaxDCAOrders < 0 || InpMaxDCAOrders > 20) err = "InpMaxDCAOrders må være 0-20.";
   else if(InpStepATR < 0 || InpMinStepPct <= 0)      err = "InpMinStepPct må være over 0 og InpStepATR 0 eller mer.";
   else if(InpTPSteps <= 0)                           err = "InpTPSteps må være over 0.";
   else if(InpLockPct < 0)                            err = "InpLockPct må være 0 eller mer.";
   else if(InpLotScaleMult < 1.0 || InpLotScaleMult > 2.0) err = "InpLotScaleMult må være 1-2.";
   else if(InpInitialBalance < 0)                     err = "InpInitialBalance må være 0 eller mer.";
   else if(InpSizeMode == SIZE_RISK && (InpRiskPercent <= 0 || InpRiskPercent > 10)) err = "InpRiskPercent må være over 0 og maks 10.";
   else if(InpSizeMode == SIZE_RISK && InpDailyLossPct > 0 && InpRiskPercent >= InpDailyLossPct) err = "InpRiskPercent må være lavere enn InpDailyLossPct.";
   else if(InpExitMode != EXIT_TP && InpTrailSteps <= 0) err = "InpTrailSteps må være over 0.";
   else if(AccountInfoInteger(ACCOUNT_MARGIN_MODE) != ACCOUNT_MARGIN_MODE_RETAIL_HEDGING) err = "Kontoen må være en hedging-konto.";
   if(err != "")
     {
      Print("WZ_DCA: ", err);
      Alert("WZ_DCA: ", err);
      return(INIT_PARAMETERS_INCORRECT);
     }

   g_tester = (bool)MQLInfoInteger(MQL_TESTER);
   g_trade.SetExpertMagicNumber((ulong)InpMagic);
   g_trade.SetDeviationInPoints(InpSlippagePts);
   g_trade.SetTypeFillingBySymbol(_Symbol);

   if(InpTrendEMA > 0)
     {
      g_ema = iMA(_Symbol, InpTrendTF, InpTrendEMA, 0, MODE_EMA, PRICE_CLOSE);
      if(g_ema == INVALID_HANDLE) { Print("WZ_DCA: fikk ikke laget EMA"); return(INIT_FAILED); }
     }

   g_pre = "WZDCA_" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "_" + _Symbol + "_" + IntegerToString(InpMagic) + "_";
   if(g_tester) GlobalVariablesDeleteAll(g_pre);
   // Virker én gang, også om den blir stående på true gjennom en omstart.
   if(!InpResetHalt) GlobalVariableDel(g_pre + "reset");
   else if(GVGet(g_pre + "reset", 0) == 0)
     {
      GlobalVariableDel(g_pre + "halt");
      GlobalVariableDel(g_pre + "dayhalt");
      GlobalVariableDel(g_pre + "day");
      GlobalVariableDel(g_pre + "base");
      GlobalVariableSet(g_pre + "reset", 1);
      Print("WZ_DCA: nytt forsøk, stoppen er opphevet. Sett InpResetHalt tilbake til false.");
     }
   g_halt    = GVGet(g_pre + "halt", 0) > 0;
   g_dayKey  = (int)GVGet(g_pre + "day", 0);
   g_dayBase = GVGet(g_pre + "daybase", 0);
   g_dayHalt = GVGet(g_pre + "dayhalt", 0) > 0;
   // Bare ved første oppstart: senere kan balansen ha vokst eller falt.
   double bal = AccountInfoDouble(ACCOUNT_BALANCE);
   if(InpInitialBalance > 0 && g_dayKey == 0 && MathAbs(bal / InpInitialBalance - 1.0) > 0.25)
     {
      string warn = StringFormat("Balansen er %.0f, men InpInitialBalance er %.0f. Sett InpInitialBalance til startkapitalen på kontoen.", bal, InpInitialBalance);
      Print("WZ_DCA: ", warn);
      Alert("WZ_DCA: ", warn);
      return(INIT_PARAMETERS_INCORRECT);
     }
   if(InpInitialBalance > 0) g_base = InpInitialBalance;
   else
     {
      g_base = GVGet(g_pre + "base", 0);
      if(g_base <= 0) g_base = bal;
      if(g_base <= 0) { Print("WZ_DCA: kontoen har ingen balanse ennå, prøver igjen ved neste oppstart"); return(INIT_FAILED); }
     }
   GlobalVariableSet(g_pre + "base", g_base);
   for(int d = 0; d < 2; d++)
     {
      LoadRound(d);
      g_nextTry[d] = 0; g_nextFix[d] = 0; g_nextClose[d] = 0;
      // En retning som er slått av, får fortsatt stoppen sin fulgt opp, men ingen nye ordre.
     }
   EventSetTimer(2);

   g_bar = 0;
   Print("WZ_DCA v3.10 startet på ", _Symbol, ", risiko ", DoubleToString(InpRiskPercent, 2), " % av ", DoubleToString(g_base, 0), " per runde");
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   if(g_ema != INVALID_HANDLE) IndicatorRelease(g_ema);
   Comment("");
   if(InpCloseOnRemove && reason == REASON_REMOVE)
      for(int d = 0; d < 2; d++) CloseAll(d);
  }

void OnTick()  { Run(); }
void OnTimer() { if(!g_tester) Run(); }

void Run()
  {
   if(Bid() <= 0 || Ask() <= 0) return;
   g_why = "";
   bool canTrade = MQLInfoInteger(MQL_TRADE_ALLOWED) && TerminalInfoInteger(TERMINAL_TRADE_ALLOWED);
   if(!canTrade) g_why = "Algo Trading er av";
   else
     {
      CheckGuards();
      UpdateSignal();
      for(int d = 0; d < 2; d++) Process(d);
     }
   if(!g_tester) DrawInfo();
  }

// Regner ATR, effektivitet og candle-retning én gang per lukkede candle.
void UpdateSignal()
  {
   datetime bar = iTime(_Symbol, InpSignalTF, 0);
   if(bar == 0 || bar == g_bar) return;
   int day = MathMax(2, 86400 / PeriodSeconds(InpSignalTF)), need = MathMax(day, 100) + 1;
   MqlRates r[];
   if(CopyRates(_Symbol, InpSignalTF, 1, need, r) != need) return;
   g_bar = bar;
   double tr = 0, move = 0;
   for(int i = need - 100; i < need; i++) tr += MathMax(r[i].high, r[i - 1].close) - MathMin(r[i].low, r[i - 1].close);
   for(int i = need - day; i < need; i++) move += MathAbs(r[i].close - r[i - 1].close);
   g_atr = tr / 100.0;
   g_er = move > 0 ? MathAbs(r[need - 1].close - r[need - 1 - day].close) / move : 1.0;
   g_candle = r[need - 1].close > r[need - 1].open ? 1 : (r[need - 1].close < r[need - 1].open ? -1 : 0);
  }

//+------------------------------------------------------------------+
//| Kontovakt                                                        |
//+------------------------------------------------------------------+
void CheckGuards()
  {
   double bal = AccountInfoDouble(ACCOUNT_BALANCE), eq = AccountInfoDouble(ACCOUNT_EQUITY);
   int day = (int)(((long)TimeCurrent() - InpServerMinusCET * 3600) / 86400);
   if(day != g_dayKey)
     {
      g_dayKey = day;
      g_dayBase = bal;
      g_dayHalt = false;
      GlobalVariableSet(g_pre + "day", g_dayKey);
      GlobalVariableSet(g_pre + "daybase", g_dayBase);
      GlobalVariableSet(g_pre + "dayhalt", 0);
     }
   if(InpDailyLossPct > 0 && !g_dayHalt && eq <= g_dayBase - g_base * InpDailyLossPct / 100.0)
     {
      g_dayHalt = true;
      GlobalVariableSet(g_pre + "dayhalt", 1);
      CloseForGuard(StringFormat("dagstap %.1f %%, ingen handel før midnatt norsk tid", InpDailyLossPct));
     }
   if(g_halt) return;
   string msg = "";
   // Uten åpne runder stopper den også når det er for lite igjen til en ny runde.
   bool   flat = g_r[0].placed == 0 && g_r[1].placed == 0;
   double rest = flat && InpSizeMode == SIZE_RISK ? 0.25 * g_base * InpRiskPercent / 100.0 : 0;
   if(InpMaxLossPct > 0 && eq <= g_base * (1.0 - InpMaxLossPct / 100.0) + rest)
      msg = StringFormat("totaltap %.1f %%, stoppet til InpResetHalt = true", InpMaxLossPct);
   else if(InpTargetPct > 0 && eq >= g_base * (1.0 + InpTargetPct / 100.0))
      msg = StringFormat("målet på %.1f %% er nådd, stoppet til InpResetHalt = true", InpTargetPct);
   if(msg == "") return;
   g_halt = true;
   GlobalVariableSet(g_pre + "halt", 1);
   CloseForGuard(msg);
  }

void CloseForGuard(const string why)
  {
   Print("WZ_DCA KONTOVAKT: ", why);
   if(!g_tester) Alert("WZ_DCA ", _Symbol, ": ", why);
   for(int d = 0; d < 2; d++)
      if(g_r[d].placed > 0) { g_r[d].closing = true; SaveRound(d); }
  }

//+------------------------------------------------------------------+
//| Én retning                                                       |
//+------------------------------------------------------------------+
void Process(const int d)
  {
   Stats s;
   ReadStats(d, s);
   if(s.count == 0)
     {
      if(g_r[d].placed > 0) FinishRound(d);
      else if(Enabled(d))   TryStart(d);
      return;
     }
   g_r[d].flatSince = 0;

   // Posisjoner uten lagret runde (slettede globale variabler): bygg den opp igjen.
   if(g_r[d].placed <= 0 || g_r[d].first <= 0)
     {
      g_r[d].placed = s.count;
      g_r[d].first = s.first;
      g_r[d].firstLot = s.firstLot;
      g_r[d].started = s.firstTime;
      g_r[d].lastOrder = s.lastTime;
      SaveRound(d);
      Print("WZ_DCA: fant ", s.count, " åpne ", Name(d), "-posisjoner, fortsetter runden.");
     }
   if(g_r[d].step <= 0)
     {
      double dist = s.tightSL > 0 ? Sign(d) * (g_r[d].first - s.tightSL) / g_r[d].first * 100.0 : 0;
      g_r[d].step = dist > 0 ? dist / (InpMaxDCAOrders + InpSLSteps) : InpMinStepPct;
      g_r[d].maxAdd = s.count - 1;
      SaveRound(d);
     }
   if(g_r[d].placed < s.count) { g_r[d].placed = s.count; SaveRound(d); }

   if(g_r[d].closing) { CloseAll(d); return; }

   int    sg = Sign(d);
   double px = ExitPrice(d);
   double step = g_r[d].step;
   double stop = HardStop(d, g_r[d].first, step);
   double lock = s.avg * (1.0 + sg * InpLockPct / 100.0);
   double goal = InpExitMode == EXIT_TRAIL ? InpLockPct + InpTrailSteps * step : MathMax(InpTPSteps * step, InpLockPct);
   double tp = TickRound(s.avg * (1.0 + sg * goal / 100.0));

   if(InpBEWhenFull && g_r[d].placed > g_r[d].maxAdd && g_r[d].maxAdd > 0 && g_r[d].best == 0)
      tp = TickRound(lock);
   else if(InpExitMode != EXIT_TP || g_r[d].best > 0)
     {
      // Trailing: følger beste pris, men aldri dårligere enn snitt + låst gevinst.
      if(g_r[d].best == 0 && sg * (px - tp) >= 0) { g_r[d].best = px; SaveRound(d); }
      if(g_r[d].best > 0)
        {
         if(sg * (px - g_r[d].best) > 0) { g_r[d].best = px; GlobalVariableSet(GV(d, "best"), px); }
         double trail = g_r[d].best - sg * s.avg * InpTrailSteps * step / 100.0;
         stop = TickRound(sg * (trail - lock) > 0 ? trail : lock);
        }
      tp = 0;
     }
   // Stoppen flyttes aldri lenger unna enn der den alt ligger.
   if(s.tightSL > 0 && sg * (s.tightSL - stop) > 0) stop = s.tightSL;

   // Sikkerhetsnett hvis megleren ikke har tatt SL/TP.
   bool late = InpMaxHours > 0 && TimeCurrent() - g_r[d].started >= InpMaxHours * 3600;
   if(late || sg * (px - stop) <= 0 || (tp > 0 && sg * (px - tp) >= 0))
     {
      g_r[d].closing = true;
      SaveRound(d);
      CloseAll(d);
      return;
     }
   SyncLevels(d, stop, tp);

   if(Enabled(d) && g_r[d].best == 0 && !g_halt && !g_dayHalt) TryAdd(d, stop);
  }

void TryStart(const int d)
  {
   if(g_halt)    { g_why = "full stopp"; return; }
   if(g_dayHalt) { g_why = "dagstap nådd, venter til neste dag"; return; }
   if(InpMaxRounds > 0 && g_rounds >= InpMaxRounds) { g_why = "maks antall runder nådd"; return; }
   if(TimeCurrent() < g_r[d].pauseUntil) { g_why = "pause etter tap til " + TimeToString(g_r[d].pauseUntil); return; }
   if(TimeCurrent() < g_nextTry[d]) { g_why = "venter etter avvist ordre"; return; }
   if(!SpreadOK()) { g_why = "for høy spread"; return; }
   if(!TrendOK(d)) { if(g_why == "") g_why = "feil side av EMA"; return; }
   if(g_atr <= 0) { g_why = "venter på candle-data"; return; }
   if(InpMaxER > 0 && g_er >= InpMaxER) { g_why = "markedet trender, venter på range"; return; }
   double px = EntryPrice(d);
   double step = MathMax(InpStepATR * g_atr / px * 100.0, InpMinStepPct);
   if(step * (InpMaxDCAOrders + InpSLSteps) >= 50.0) { g_why = "for store svingninger"; return; }
   int adds = 0;
   double lot = FirstLot(d, px, step, adds);
   if(lot <= 0) { g_nextTry[d] = TimeCurrent() + 60; return; }
   if(!SendOrder(d, lot, HardStop(d, px, step), 0)) return;
   double fill = g_trade.ResultPrice();
   g_r[d].placed = 1;
   g_r[d].first = fill > 0 ? fill : px;
   g_r[d].firstLot = lot;
   g_r[d].step = step;
   g_r[d].maxAdd = adds;
   g_r[d].best = 0;
   g_r[d].started = TimeCurrent();
   g_r[d].lastOrder = TimeCurrent();
   g_r[d].closing = false;
   g_r[d].flatSince = 0;
   SaveRound(d);
  }

void TryAdd(const int d, const double stop)
  {
   int k = g_r[d].placed;
   if(k > g_r[d].maxAdd) return;
   if(InpWaitBounce && g_candle != Sign(d)) return;
   if(TimeCurrent() - g_r[d].lastOrder < InpCooldownMin * 60) return;
   if(TimeCurrent() < g_nextTry[d]) return;
   double px = EntryPrice(d);
   if(Sign(d) * (px - RungPrice(d, g_r[d].first, g_r[d].step, k)) > 0) return;
   if(!SpreadOK()) return;
   double lot = StepLot(g_r[d].firstLot, k);
   if(lot <= 0) return;
   if(!SendOrder(d, lot, stop, k)) return;
   g_r[d].placed = k + 1;
   g_r[d].lastOrder = TimeCurrent();
   SaveRound(d);
  }

bool SendOrder(const int d, const double lot, const double sl, const int k)
  {
   string cm = InpComment + (k == 0 ? " start" : " #" + IntegerToString(k));
   bool ok = d == 0 ? g_trade.Buy(lot, _Symbol, Ask(), sl, 0, cm) : g_trade.Sell(lot, _Symbol, Bid(), sl, 0, cm);
   if(ok && TradeDone())
     {
      Print("WZ_DCA: ", Name(d), (k == 0 ? " ny runde, " : " påfyll #" + IntegerToString(k) + ", "), DoubleToString(lot, 2),
            " lot, SL ", DoubleToString(sl, _Digits));
      return true;
     }
   Print("WZ_DCA: ordre avvist (", g_trade.ResultRetcode(), " ", g_trade.ResultRetcodeDescription(), "), prøver igjen om 1 min");
   g_nextTry[d] = TimeCurrent() + 60;
   return false;
  }

// Legger samme SL og TP på alle posisjonene i runden.
void SyncLevels(const int d, const double stop, const double tp)
  {
   if(TimeCurrent() < g_nextFix[d]) return;
   double tol = MathMax(_Point * 2, ExitPrice(d) * 0.00005);
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = 0;
      if(!PickPosition(i, d, t)) continue;
      double sl0 = PositionGetDouble(POSITION_SL), tp0 = PositionGetDouble(POSITION_TP);
      if(sl0 > 0 && MathAbs(sl0 - stop) <= tol && MathAbs(tp0 - tp) <= tol) continue;
      if(!g_trade.PositionModify(t, stop, tp) || !TradeDone())
        {
         Print("WZ_DCA: fikk ikke endret SL/TP på ", t, " (", g_trade.ResultRetcode(), "), EA-en passer nivåene selv");
         g_nextFix[d] = TimeCurrent() + 10;
         return;
        }
     }
  }

// Prøver på nytt til alt er lukket (g_r[d].closing står på til da).
void CloseAll(const int d)
  {
   if(TimeCurrent() < g_nextClose[d]) return;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = 0;
      if(!PickPosition(i, d, t)) continue;
      if(!g_trade.PositionClose(t) || !TradeDone())
        {
         Print("WZ_DCA: fikk ikke lukket ", t, " (", g_trade.ResultRetcode(), "), prøver igjen");
         g_nextClose[d] = TimeCurrent() + 5;
        }
     }
  }

//+------------------------------------------------------------------+
//| Runden er tom: finn resultatet og sett pause etter tap           |
//+------------------------------------------------------------------+
void FinishRound(const int d)
  {
   if(g_r[d].flatSince == 0) g_r[d].flatSince = TimeCurrent();
   double pl = 0;
   bool known = RoundPL(d, pl);
   // Historikken kan komme litt etter at posisjonen er borte.
   if(!known && TimeCurrent() - g_r[d].flatSince < 60) return;
   if(known)
     {
      g_rounds++;
      if(pl >= 0) g_wins++;
      g_sumPL += pl;
      Print("WZ_DCA: ", Name(d), "-runde ferdig, ", g_r[d].placed, " ordre, resultat ", DoubleToString(pl, 2));
     }
   else Print("WZ_DCA: fant ikke resultatet av runden i historikken, tar pause som etter et tap.");
   if(!known || pl < 0) g_r[d].pauseUntil = TimeCurrent() + InpPauseAfterLossMin * 60;
   ClearRound(d);
   SaveRound(d);
  }

// Summerer alle deals på posisjonene i runden, også de som er lukket for hånd.
bool RoundPL(const int d, double &pl)
  {
   pl = 0;
   if(!HistorySelect(g_r[d].started - 60, TimeCurrent() + 86400)) return false;
   long ids[];
   int n = 0, total = HistoryDealsTotal();
   double volIn = 0, volOut = 0;
   for(int i = 0; i < total; i++)
     {
      ulong t = HistoryDealGetTicket(i);
      if(t == 0 || HistoryDealGetString(t, DEAL_SYMBOL) != _Symbol) continue;
      if(HistoryDealGetInteger(t, DEAL_ENTRY) == DEAL_ENTRY_IN)
        {
         if(HistoryDealGetInteger(t, DEAL_MAGIC) != InpMagic) continue;
         if(HistoryDealGetInteger(t, DEAL_TYPE) != (d == 0 ? DEAL_TYPE_BUY : DEAL_TYPE_SELL)) continue;
         ArrayResize(ids, n + 1);
         ids[n] = HistoryDealGetInteger(t, DEAL_POSITION_ID);
         n++;
         volIn += HistoryDealGetDouble(t, DEAL_VOLUME);
        }
      else
        {
         bool mine = false;
         long id = HistoryDealGetInteger(t, DEAL_POSITION_ID);
         for(int j = 0; j < n && !mine; j++) mine = ids[j] == id;
         if(!mine) continue;
         volOut += HistoryDealGetDouble(t, DEAL_VOLUME);
        }
      pl += HistoryDealGetDouble(t, DEAL_PROFIT) + HistoryDealGetDouble(t, DEAL_SWAP) + HistoryDealGetDouble(t, DEAL_COMMISSION);
     }
   return n > 0 && volOut >= volIn - 1e-8;
  }

//+------------------------------------------------------------------+
//| Filtre                                                           |
//+------------------------------------------------------------------+
bool SpreadOK()
  {
   return InpMaxSpreadPct <= 0 || (Ask() - Bid()) <= Bid() * InpMaxSpreadPct / 100.0;
  }

// Siste lukkede EMA-verdi mot prisen nå.
bool TrendOK(const int d)
  {
   if(InpTrendEMA <= 0) return true;
   double v[1];
   if(BarsCalculated(g_ema) < InpTrendEMA || CopyBuffer(g_ema, 0, 1, 1, v) != 1) { g_why = "venter på EMA-data"; return false; }
   return Sign(d) * (Bid() - v[0]) > 0;
  }

//+------------------------------------------------------------------+
//| Status på charten                                                |
//+------------------------------------------------------------------+
void DrawInfo()
  {
   string cur = AccountInfoString(ACCOUNT_CURRENCY);
   string t = "WZ_DCA v3.10  " + _Symbol + "\n";
   t += StringFormat("Risiko %.2f %% av %.0f per runde. I dag %+.2f %%, totalt %+.2f %%\n", InpRiskPercent, g_base,
                     (AccountInfoDouble(ACCOUNT_EQUITY) - g_dayBase) / g_base * 100.0,
                     (AccountInfoDouble(ACCOUNT_EQUITY) / g_base - 1.0) * 100.0);
   t += StringFormat("Runder siden oppstart: %d (%d vunnet), sum %.2f %s\n", g_rounds, g_wins, g_sumPL, cur);
   for(int d = 0; d < 2; d++)
     {
      Stats s;
      ReadStats(d, s);
      if(s.count == 0) continue;
      double stop = s.tightSL > 0 ? s.tightSL : HardStop(d, g_r[d].first, g_r[d].step), risk = 0;
      ENUM_ORDER_TYPE type = d == 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      if(!OrderCalcProfit(type, _Symbol, s.volume, s.avg, stop, risk)) risk = 0;
      t += StringFormat("\n%s: %d ordre, %.2f lot, snitt %s\n", Name(d), s.count, s.volume, DoubleToString(s.avg, _Digits));
      t += StringFormat("Nå %.2f %s, ved stopp %s: %.2f %s\n", s.profit, cur, DoubleToString(stop, _Digits), risk, cur);
      if(g_r[d].closing) t += "Lukker alt ...\n";
     }
   if(g_note != "") t += "\n" + g_note + "\n";
   if(g_why != "") t += "\nIngen ny runde: " + g_why + "\n";
   Comment(t);
  }
//+------------------------------------------------------------------+
