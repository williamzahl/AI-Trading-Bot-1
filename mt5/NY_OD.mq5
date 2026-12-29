//+------------------------------------------------------------------+
//| NY_OD.mq5  (v4.44)                                               |
//| NAS100 premarket-range breakout ved NY cash open, med US500-filter|
//|                                                                  |
//| Regler (NY-tid, Pepperstone servertid = NY + 7 t):               |
//| 1. Range = high/low NAS100 M1 09:00-09:29 (15:00-15:29 Oslo).    |
//| 2. Første M1-candle som tar range-high eller -low må komme i     |
//|    09:30 eller 09:31. Tar samme candle begge sider: ingen trade. |
//| 3. Entry på close av første candle (innen 5 min etter sweepet)   |
//|    som lukker utenfor rangen på samme side.                      |
//| 4. Hopp over hvis US500 brøt sin range på samme side foer NAS.    |
//| 5. NAS må være >= InpMinRS_bp sterkere enn US500 siden 09:00     |
//|    (i bruddretningen, i basispunkter: 6 = 0,06 %-poeng).         |
//| 6. SL = motsatt side av rangen (minst InpMinSLPct av prisen).    |
//| 7. TP = 10R. Ved +2R: legg til 1/2 posisjon, SL på alt til entry.|
//|    v4.30: fra +5R følger SL på alt 3R bak beste pris (lukkede    |
//|    M1-barer). Backtest des. 2021-nov. 2026: +296R / DD 15R mot   |
//|    +273R / 15R for TP 8R uten trailing (siste 12 mnd +92 mot +82)|
//|    Melder SL/TP som er flyttet manuelt til Telegram.             |
//| 8. Alt lukkes 16:00 NY (22:00 Oslo). Maks én handel per dag.     |
//| 10. v4.42 (InpNewsBias = true, konto 3): ingen handel mot nyhets- |
//|    BIAS laast 09:00 NY (Render: only=long/short i heartbeat).     |
//|    NEUTRAL, utdatert (>10 min) eller ingen svar = begge veier.    |
//| 9. v4.40 (NY-OD-3, InpBias = true): bruddet tas bare hvis ukens   |
//|    candle saa langt (09:29-close mot ukens aapning, W1) ELLER     |
//|    08:00->09:29 NY (07:59-close til 09:29-close) gaar samme vei.  |
//|    Ingen handel paa CPI- og FOMC-dager (NY-dato, liste i koden +  |
//|    InpExtraSkip). Backtest 2021-26: 0,51R -> 0,73R per handel.    |
//| Risiko (v4.20): InpChallenge = true -> 1,0 % (fase 1 og 2),       |
//| false -> 0,6 % (funded). Halveres når balansen er mer enn         |
//| InpDDHalvePct under toppen.                                       |
//| Felles kontovakt med SMT-X1R (samme konto): ingen nye handler ved |
//| 4 % dagstap / 9 % totaltap paa equity, lukk ALT ved 4,5 % / 9,5 % |
//| (FTMO-dag = midnatt Praha-tid). Stoppflaggene deles via globale   |
//| variabler FTMO_GUARD_*, saa stopper én EA, stopper begge.         |
//| v4.44 (InpMaxMarginPct > 0, smaa kontoer): loten kuttes naar den  |
//| trenger mer enn saa mange % av ledig margin. 0 = av = som foer.   |
//| v4.1: melder status og handler til Render/Telegram (valgfritt,    |
//| InpKey). Handelen avhenger ikke av at Render svarer.              |
//+------------------------------------------------------------------+
#property copyright "NY-OD"
#property description "NY-OD v4.44 (tidligere NYSE Opening Drive): NAS100 breakout ved NY open (15:30) med US500-filter. Kun 1 handel per dag. Felles kontovakt med SMT-EMA. Magic 260930."
#property version   "4.44"
#property strict

#include <Trade/Trade.mqh>

input string InpSymNas        = "US100.cash"; // NAS-symbol (handles). Pepperstone: NAS100
input string InpSymSpx        = "US500.cash"; // US500-symbol (filter). Pepperstone: US500
input bool   InpChallenge     = true;      // Challenge (fase 1/2) = true, funded = false
input double InpRiskChallenge = 1.0;       // Risiko per handel i challenge (% av balansen)
input double InpRiskFunded    = 0.6;       // Risiko per handel naar funded (% av balansen)
input double InpDDHalvePct    = 5.0;       // Halver risiko når balansen er så mange % under toppen (0 = av)
input double InpMaxMarginPct  = 0;         // Maks % av ledig margin per ordre, kutter loten (0 = av). Smaa kontoer: 90
input double InpTP_R          = 10.0;      // Take profit i R
input double InpTrailStartR   = 5.0;       // Trailing SL: start ved +R (0 = av)
input double InpTrailDistR    = 3.0;       // Trailing SL: avstand bak beste pris (R)
input double InpAddAtR        = 2.0;       // Legg til posisjon ved +R (0 = av)
input double InpAddSize       = 0.5;       // Størrelse på påfyll (andel av første posisjon)
input double InpMinRS_bp      = 6.0;       // Min relativ styrke NAS vs US500 (bp)
input bool   InpSkipUSFirst   = true;      // Hopp over hvis US500 bryter først
input int    InpRangeMin      = 30;        // Range-lengde før open (min)
input int    InpBreakWindow   = 2;         // Sweep må skje innen så mange min etter 09:30
input int    InpConfirmWait   = 5;         // Maks min fra sweep til close utenfor
input int    InpExitNYMin     = 960;       // Tidsstopp, minutter etter midnatt NY (960 = 16:00)
input double InpMinSLPct      = 0.025;     // Min SL-avstand i % av pris
input double InpMaxSpreadPts  = 5.0;       // Maks spread NAS ved entry (indekspoeng)
input int    InpServerMinusNY = 7;         // Servertid minus NY-tid (Pepperstone = 7)
input long   InpMagic         = 260930;    // Magic number
input int    InpSlippagePts   = 300;       // Maks slippage (i points, 300 = 3,0 indekspoeng på NAS100)
input string InpBaseUrl       = "https://smt-webhook-4dgq.onrender.com"; // Render-adresse (Telegram)
input string InpKey           = "";        // EA-nøkkel (EA_KEY_KONTO2 i Render). Tom = ingen melding
input string InpStrategyId    = "nyod";    // Strategi-id i strategies.yaml
input group "NY-OD-3: bias-filter"
input bool   InpBias          = false;     // NY-OD-3: krev uke ELLER 08:00-09:29 i bruddretning + hopp over CPI/FOMC
input bool   InpSkipCPIFOMC   = true;      // (naar InpBias) ingen handel paa CPI- og FOMC-dager
input string InpExtraSkip     = "";        // Ekstra NY-datoer uten handel, f.eks. "2028-01-12,2028-01-26"
input bool   InpNewsBias      = false;     // Ingen handel mot nyhets-BIAS fra Render (laast 09:00 NY, konto 3)
input group "Felles kontovakt (deles med SMT-X1R paa samme konto)"
input double InpInitialBalance  = 50000;   // Startbalanse (FTMO 50k)
input double InpStopDailyPct    = 4.0;     // Ingen nye handler ved dagstap % (0 = av)
input double InpStopMaxPct      = 9.0;     // Ingen nye handler ved totaltap % (0 = av)
input double InpFlattenDailyPct = 4.5;     // Lukk ALT ved dagstap % (0 = av)
input double InpFlattenMaxPct   = 9.5;     // Lukk ALT ved totaltap % (0 = av)
input bool   InpClearMaxHalt    = false;   // Sett til true én gang for aa oppheve kontostopp (totaltap)

// v4.42: nyhets-BIAS fra siste heartbeat ("long", "short" eller "" = begge)
string   g_newsOnly = "";   // "long", "short" eller "" (begge) fra siste heartbeat
datetime g_newsAt = 0;

CTrade trade;

// ---- dagsstatus
int      g_day = -1;          // NY-dato (yyyymmdd) som er behandlet
int      g_state = 0;         // 0 venter, 1 skanner sweep, 2 venter close utenfor, 3 ferdig
double   g_rH, g_rL, g_sH, g_sL, g_n0, g_s0;
int      g_side = 0, g_k = -1;
datetime g_lastBar = 0;
// ---- posisjonsstatus
ulong    g_ticket1 = 0;
double   g_entry = 0, g_risk = 0, g_tp = 0, g_lot1 = 0;
int      g_dir = 0;
bool     g_added = false;
string   GV_PEAK, GV_HALTMAX, GV_HALTDAY;
int      g_srvOffset = 0;   // servertid - UTC (sek)
bool     g_tester = false;
double   g_dayLossPct = 0, g_totLossPct = 0;
double RiskPct() { return InpChallenge ? InpRiskChallenge : InpRiskFunded; }

//+------------------------------------------------------------------+
// Felles sjekk (v4.41/v3.56): US500-symbolet maa vaere et annet marked enn NAS.
// Samme symbol (eller to NASDAQ-symboler) gir relativ styrke 0 og ingen SMT.
bool SymbolsDiffer(const string nas, const string spx, string &why)
  {
   why = "";
   if(nas == spx) { why = "InpSymNas og InpSymSpx er samme symbol (" + nas + "). InpSymSpx skal vaere US500-symbolet."; return false; }
   double pn = SymbolInfoDouble(nas, SYMBOL_BID), ps = SymbolInfoDouble(spx, SYMBOL_BID);
   if(pn <= 0 || ps <= 0) { MqlRates a[]; if(CopyRates(nas, PERIOD_D1, 0, 1, a) == 1) pn = a[0].close;
                            if(CopyRates(spx, PERIOD_D1, 0, 1, a) == 1) ps = a[0].close; }
   if(pn > 0 && ps > 0 && MathAbs(ps / pn - 1.0) < 0.15)
     { why = StringFormat("%s (%.1f) og %s (%.1f) har nesten samme pris: InpSymSpx skal vaere US500, ikke NASDAQ.", nas, pn, spx, ps); return false; }
   return true;
  }

int OnInit()
  {
   if(!SymbolSelect(InpSymNas, true) || !SymbolSelect(InpSymSpx, true))
     { Print("NY-OD: finner ikke ", InpSymNas, " eller ", InpSymSpx); return(INIT_PARAMETERS_INCORRECT); }
   string symWhy;
   if(!SymbolsDiffer(InpSymNas, InpSymSpx, symWhy))
     { Print("NY-OD: ", symWhy); Alert("NY-OD: ", symWhy); return(INIT_PARAMETERS_INCORRECT); }
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpSlippagePts);
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   GV_PEAK  = "NYSE_OD_peak_"  + IntegerToString(login);
   // Felles stoppflagg for alle EA-ene paa kontoen (samme navn i SMT_X1R.mq5)
   GV_HALTMAX = "FTMO_GUARD_haltmax_" + IntegerToString(login);
   GV_HALTDAY = "FTMO_GUARD_haltday_" + IntegerToString(login);
   if(InpClearMaxHalt && GlobalVariableCheck(GV_HALTMAX)) { GlobalVariableDel(GV_HALTMAX); Print("NY-OD: kontostopp opphevet (gjelder begge EA-ene)."); }
   g_tester = (bool)MQLInfoInteger(MQL_TESTER);
   UpdateSrvOffset();
   double bal = AccountInfoDouble(ACCOUNT_BALANCE);
   if(!GlobalVariableCheck(GV_PEAK)) GlobalVariableSet(GV_PEAK, bal);
   RecoverPosition();
   EventSetTimer(1);
   Say(StringFormat("NY-OD v4.44%s startet paa konto %I64d. Modus %s, risiko %.2f %%, NY = server - %d t. Symboler: %s mot %s.", InpBias ? " (NY-OD-3: bias + CPI/FOMC)" : "", login,
                    InpChallenge ? "CHALLENGE" : "FUNDED", RiskPct(), InpServerMinusNY, InpSymNas, InpSymSpx));
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason) { EventKillTimer(); SendBye(reason); }
void OnTimer() { UpdateSrvOffset(); Guard(); Step(); NetPump(); }
void OnTick()  { Step(); }

//+------------------------------------------------------------------+
//| Tidshjelpere                                                     |
//+------------------------------------------------------------------+
datetime ToNY(datetime srv) { return srv - InpServerMinusNY * 3600; }
int NYMin(datetime srv) { MqlDateTime t; TimeToStruct(ToNY(srv), t); return t.hour * 60 + t.min; }
int NYDate(datetime srv) { MqlDateTime t; TimeToStruct(ToNY(srv), t); return t.year * 10000 + t.mon * 100 + t.day; }
int NYDow(datetime srv) { MqlDateTime t; TimeToStruct(ToNY(srv), t); return t.day_of_week; }
// servertid for NY-minutt m samme NY-dag som srv
datetime SrvAtNYMin(datetime srv, int m)
  {
   datetime ny = ToNY(srv);
   MqlDateTime t; TimeToStruct(ny, t); t.hour = 0; t.min = 0; t.sec = 0;
   return StructToTime(t) + m * 60 + InpServerMinusNY * 3600;
  }

bool BarAt(const string sym, datetime t, MqlRates &r)
  {
   int sh = iBarShift(sym, PERIOD_M1, t, true);
   if(sh < 0) return false;
   MqlRates a[];
   if(CopyRates(sym, PERIOD_M1, sh, 1, a) != 1) return false;
   r = a[0];
   return true;
  }

bool RangeOf(const string sym, datetime from, datetime to, double &hi, double &lo, double &firstClose)
  {
   MqlRates a[];
   int n = CopyRates(sym, PERIOD_M1, from, to - 60, a);
   if(n < InpRangeMin / 2) return false;
   hi = -DBL_MAX; lo = DBL_MAX;
   for(int i = 0; i < n; i++) { hi = MathMax(hi, a[i].high); lo = MathMin(lo, a[i].low); }
   firstClose = a[0].close;   // close av 09:00-candlen
   return true;
  }

//+------------------------------------------------------------------+
void Step()
  {
   ManagePosition();
   datetime srv = TimeTradeServer();
   if(NYMin(srv) >= InpExitNYMin && NYMin(srv) < InpExitNYMin + 240) CloseAll("tidsstopp");

   datetime lastClosed = iTime(InpSymNas, PERIOD_M1, 1);
   if(lastClosed == 0 || lastClosed == g_lastBar) return;
   g_lastBar = lastClosed;
   OnClosedBar(lastClosed);
  }

//+------------------------------------------------------------------+
void OnClosedBar(datetime bt)
  {
   int day = NYDate(bt), m = NYMin(bt), dow = NYDow(bt);
   if(day != g_day) { g_day = day; g_state = 0; g_side = 0; g_k = -1; }
   if(dow == 0 || dow == 6) return;
   int openMin = 570;
   if(g_state == 3) return;

   if(g_state == 0)
     {
      if(m != openMin) { if(m > openMin) g_state = 3; return; }
      datetime a = SrvAtNYMin(bt, openMin - InpRangeMin), b = SrvAtNYMin(bt, openMin);
      if(!RangeOf(InpSymNas, a, b, g_rH, g_rL, g_n0) || !RangeOf(InpSymSpx, a, b, g_sH, g_sL, g_s0))
        { Say("Ingen NY-OD-trade i dag: mangler premarket-data"); g_state = 3; return; }
      if(PositionsForMagic() > 0) { g_state = 3; return; }
      g_state = 1;
      Log(StringFormat("Range klar: NAS %.1f-%.1f, US500 %.1f-%.1f. Venter paa sweep.", g_rL, g_rH, g_sL, g_sH));
     }

   int idx = m - openMin;
   MqlRates r;
   if(!BarAt(InpSymNas, bt, r)) return;

   if(g_state == 1)
     {
      if(idx >= InpBreakWindow) { g_state = 3; Say("Ingen NY-OD-trade i dag: ingen sweep av range innen vinduet"); return; }
      bool up = r.high > g_rH, dn = r.low < g_rL;
      if(up && dn) { g_state = 3; Say("Ingen NY-OD-trade i dag: begge sider av range tatt i samme candle"); return; }
      if(!up && !dn) return;
      g_side = up ? 1 : -1; g_k = idx; g_state = 2;
     }
   if(g_state == 2)
     {
      if(idx > g_k + InpConfirmWait) { g_state = 3; Say("Ingen NY-OD-trade i dag: ingen close utenfor range"); return; }
      bool ok = g_side > 0 ? r.close > g_rH : r.close < g_rL;
      if(!ok) return;
      g_state = 3;
      TryEnter(bt, r.close);
     }
  }

//+------------------------------------------------------------------+
// v4.40: CPI-dager (BLS) og FOMC-beslutningsdager (federalreserve.gov), NY-dato yyyymmdd.
// Kilde hentet 06.12.2026. Datoene for 2028 maa legges inn (InpExtraSkip eller her) foer de trengs.
const int NEWS_SKIP[] = {
   20261209, 20261210,                                     // FOMC 8.-9. des., CPI nov.
   20270113, 20270211, 20270310, 20270413, 20270512, 20270610, // CPI
   20270714, 20270811, 20270914, 20271014, 20271110, 20271210, // CPI
   20270127, 20270317, 20270428, 20270609, 20270728, 20270915, // FOMC
   20271027, 20271117                                      // FOMC
};
bool IsNewsSkipDay(int day)
  {
   for(int i = 0; i < ArraySize(NEWS_SKIP); i++) if(NEWS_SKIP[i] == day) return true;
   string parts[];
   int n = StringSplit(InpExtraSkip, ',', parts);
   for(int i = 0; i < n; i++)
     {
      string x = parts[i]; StringTrimLeft(x); StringTrimRight(x); StringReplace(x, "-", "");
      if(StringLen(x) == 8 && (int)StringToInteger(x) == day) return true;
     }
   return false;
  }

// NY-OD-3 bias som i backtest/nyod_plus/build.py: px = close av 09:29-candlen,
// uke = px mot ukens aapning (W1-bar), pre = px mot close av 07:59-candlen (pris kl. 08:00).
// Returnerer "" hvis handelen er OK, ellers grunnen til at den hoppes over.
string BiasBlock(datetime bt, int d)
  {
   if(!InpBias) return "";
   if(InpSkipCPIFOMC && IsNewsSkipDay(NYDate(bt))) return "CPI- eller FOMC-dag";
   MqlRates p929, p759;
   if(!BarAt(InpSymNas, SrvAtNYMin(bt, 569), p929)) return "mangler 09:29-candlen";
   int sh = iBarShift(InpSymNas, PERIOD_M1, SrvAtNYMin(bt, 479), false);
   MqlRates a[];
   if(sh < 0 || CopyRates(InpSymNas, PERIOD_M1, sh, 1, a) != 1) return "mangler 07:59-candlen";
   p759 = a[0];
   int wsh = iBarShift(InpSymNas, PERIOD_W1, SrvAtNYMin(bt, 569), false);
   double wOpen = wsh >= 0 ? iOpen(InpSymNas, PERIOD_W1, wsh) : 0;
   if(wOpen <= 0) return "mangler ukens aapning";
   double px = p929.close;
   bool wk = (px - wOpen) * d > 0;
   bool pre = (px - p759.close) * d > 0;
   Log(StringFormat("Bias: uke %s (%.1f mot aapning %.1f), 08:00-09:29 %s (%.1f mot %.1f).", wk ? "MED" : "mot", px, wOpen,
                    pre ? "MED" : "mot", px, p759.close));
   if(!wk && !pre) return "baade uka og 08:00-09:29 gaar mot bruddet";
   return "";
  }

//+------------------------------------------------------------------+
void TryEnter(datetime bt, double nasClose)
  {
   int d = g_side;
   // regel 1: US500 brøt foer NAS
   if(InpSkipUSFirst)
      for(int i = 0; i < g_k; i++)
        {
         MqlRates u;
         if(!BarAt(InpSymSpx, SrvAtNYMin(bt, 570 + i), u)) continue;
         if((d > 0 && u.high > g_sH) || (d < 0 && u.low < g_sL))
           { Say("Ingen NY-OD-trade i dag: US500 broet range foer NAS"); return; }
        }
   // regel 2: relativ styrke
   MqlRates s;
   if(!BarAt(InpSymSpx, bt, s)) { Say("Ingen NY-OD-trade i dag: mangler US500-bar"); return; }
   double rs = d * ((nasClose / g_n0 - 1.0) - (s.close / g_s0 - 1.0)) * 1e4;
   if(rs <= InpMinRS_bp) { Say(StringFormat("Ingen NY-OD-trade i dag: NAS ikke sterk nok mot US500 (%.1f bp)", rs)); return; }
   // regel 3 (v4.40, NY-OD-3): bias-filter og CPI/FOMC
   string bb = BiasBlock(bt, d);
   if(bb != "") { Say("Ingen NY-OD-trade i dag (NY-OD-3): " + bb); return; }
   // regel 4 (v4.42): nyhets-BIAS (bare en klar motsatt BIAS stopper)
   if(InpNewsBias && g_newsOnly != "" && TimeLocal() - g_newsAt < 600)
     {
      if(d > 0 && g_newsOnly == "short") { Say("Ingen NY-OD-trade i dag: nyhets-BIAS er SHORT (bruddet var opp)"); return; }
      if(d < 0 && g_newsOnly == "long")  { Say("Ingen NY-OD-trade i dag: nyhets-BIAS er LONG (bruddet var ned)"); return; }
     }

   double bal = AccountInfoDouble(ACCOUNT_BALANCE);
   double peak = MathMax(GlobalVariableGet(GV_PEAK), bal); GlobalVariableSet(GV_PEAK, peak);
   string gb = GuardBlock();
   if(gb != "") { Say("Ingen NY-OD-trade i dag: " + gb); return; }
   double riskPct = RiskPct();
   if(InpDDHalvePct > 0 && bal < peak * (1.0 - InpDDHalvePct / 100.0))
     {
      riskPct *= 0.5;
      Log(StringFormat("Risiko halvert til %.2f %%: balansen er over %.1f %% under toppen.", riskPct, InpDDHalvePct));
     }

   MqlTick tk; SymbolInfoTick(InpSymNas, tk);
   double spread = tk.ask - tk.bid;
   if(spread > InpMaxSpreadPts) { Say(StringFormat("Signal hoppet over: spread %.1f er for hoey", spread)); return; }
   double e = d > 0 ? tk.ask : tk.bid;
   double sl = d > 0 ? g_rL : g_rH;
   double minD = e * InpMinSLPct / 100.0;
   if(d > 0) sl = MathMin(sl, e - minD); else sl = MathMax(sl, e + minD);
   double risk = MathAbs(e - sl);
   double lot = LotFor(bal * riskPct / 100.0, risk);
   bool halved = riskPct < RiskPct();
   double full = lot;
   lot = CapLot(d, lot, e);
   if(lot < full && full > 0)
     {
      riskPct *= lot / full;
      Log(StringFormat("Lot kuttet fra %.2f til %.2f pga. margin (risiko %.2f %%).", full, lot, riskPct));
     }
   if(lot <= 0) { Say(full > 0 ? "Signal hoppet over: ikke nok ledig margin til minste lot" : "Signal hoppet over: lot for liten/ugyldig"); return; }
   double tp = e + d * InpTP_R * risk;
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   sl = NormalizeDouble(sl, dg); tp = NormalizeDouble(tp, dg);
   bool ok = d > 0 ? trade.Buy(lot, InpSymNas, 0, sl, tp, "NY-OD") : trade.Sell(lot, InpSymNas, 0, sl, tp, "NY-OD");
   if(!ok) { Say(StringFormat("Ordre feilet: %d %s", trade.ResultRetcode(), trade.ResultComment())); return; }
   g_ticket1 = trade.ResultOrder();
   ulong deal = trade.ResultDeal();
   if(deal > 0 && HistoryDealSelect(deal)) g_ticket1 = (ulong)HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   if(PositionSelectByTicket(g_ticket1)) e = PositionGetDouble(POSITION_PRICE_OPEN);
   g_entry = e; g_risk = MathAbs(e - sl); g_tp = tp; g_dir = d; g_lot1 = lot; g_added = false;
   Known(g_ticket1, sl, tp);
   GlobalVariableSet("NYSE_OD_risk_" + IntegerToString((long)g_ticket1), g_risk);
   PrintFormat("NY-OD: %s %.2f lot @ %.1f SL %.1f TP %.1f (risiko %.2f %%, RS %.1f bp)", d > 0 ? "LONG" : "SHORT", lot, e, sl, tp, riskPct, rs);
   ReportOpened(g_ticket1, d, e, sl, tp, lot, LotRisk(lot, g_risk), StringFormat("rs_bp=%.1f&risk_pct=%.2f&halved=%d&range_lo=%.1f&range_hi=%.1f", rs, riskPct, halved ? 1 : 0, g_rL, g_rH));
  }

double LotFor(double money, double dist)
  {
   double ts = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_SIZE);
   double tv = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_VALUE_LOSS);
   if(tv <= 0) tv = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_VALUE);
   if(ts <= 0 || tv <= 0 || dist <= 0) return 0;
   double perLot = dist / ts * tv;
   double lot = money / perLot;
   double step = SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_STEP);
   double mn = SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_MIN), mx = SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_MAX);
   lot = MathFloor(lot / step) * step;
   if(lot < mn) return 0;
   return MathMin(lot, mx);
  }

// v4.44: kutt loten til InpMaxMarginPct av ledig margin. 0 = av (loten er uendret). Gir 0 hvis minste lot ikke faar plass.
double CapLot(int d, double lot, double price)
  {
   if(InpMaxMarginPct <= 0 || lot <= 0) return lot;
   double perLot = 0;
   if(!OrderCalcMargin(d > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, InpSymNas, 1.0, price, perLot) || perLot <= 0) return lot;
   double maxLot = AccountInfoDouble(ACCOUNT_MARGIN_FREE) * InpMaxMarginPct / 100.0 / perLot;
   if(lot <= maxLot) return lot;
   double step = SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_STEP);
   maxLot = MathFloor(maxLot / step) * step;
   return maxLot < SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_MIN) ? 0 : maxLot;
  }

//+------------------------------------------------------------------+
// Trailing SL som i backtesten: beste pris fra lukkede M1-barer siden entry. Naar handelen har
// naadd +InpTrailStartR, flyttes SL paa alle NYSE-OD-posisjoner til (beste - InpTrailDistR) R.
void TrailAll()
  {
   if(g_ticket1 == 0 || InpTrailStartR <= 0 || g_risk <= 0) return;
   if(!PositionSelectByTicket(g_ticket1)) return;
   datetime lastClosed = iTime(InpSymNas, PERIOD_M1, 1);
   if(lastClosed <= 0) return;
   datetime opened = (datetime)PositionGetInteger(POSITION_TIME);
   datetime fromBar = opened - opened % 60;
   if(lastClosed < fromBar) return;
   double hi[], lo[];
   int n = CopyHigh(InpSymNas, PERIOD_M1, fromBar, lastClosed, hi);
   if(n <= 0 || CopyLow(InpSymNas, PERIOD_M1, fromBar, lastClosed, lo) != n) return;
   MqlTick t;
   if(!SymbolInfoTick(InpSymNas, t) || t.bid <= 0) return;
   double best = g_dir > 0 ? hi[ArrayMaximum(hi)] : lo[ArrayMinimum(lo)] + (t.ask - t.bid);
   double mfeR = g_dir > 0 ? (best - g_entry) / g_risk : (g_entry - best) / g_risk;
   if(mfeR < InpTrailStartR) return;
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   double tick = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_SIZE);
   double newSL = NormalizeDouble(g_entry + g_dir * (mfeR - InpTrailDistR) * g_risk, dg);
   double stopsLvl = SymbolInfoInteger(InpSymNas, SYMBOL_TRADE_STOPS_LEVEL) * SymbolInfoDouble(InpSymNas, SYMBOL_POINT);
   if(g_dir > 0 ? newSL > t.bid - stopsLvl : newSL < t.ask + stopsLvl) return;
   bool moved = false;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(!PositionSelectByTicket(tk)) continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != InpSymNas) continue;
      double sl = PositionGetDouble(POSITION_SL), tp = PositionGetDouble(POSITION_TP);
      if(g_dir > 0 ? newSL < sl + tick : (sl > 0 && newSL > sl - tick)) continue;   // bare bedre SL
      if(EAModify(tk, newSL, tp)) moved = true;
     }
   if(moved)
      PrintFormat("NY-OD: trailing SL flyttet til %.1f (beste %.2fR, SL = %+.2fR)", newSL, mfeR, mfeR - InpTrailDistR);
  }

void ManagePosition()
  {
   TrailAll();
   if(g_ticket1 == 0 || g_added || InpAddAtR <= 0) return;
   if(!PositionSelectByTicket(g_ticket1)) { g_ticket1 = 0; return; }
   MqlTick tk; if(!SymbolInfoTick(InpSymNas, tk)) return;
   double fav = g_dir > 0 ? tk.bid - g_entry : g_entry - tk.ask;
   if(fav < InpAddAtR * g_risk) return;
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   double be = NormalizeDouble(g_entry, dg);
   double step = SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_STEP);
   double addLot = CapLot(g_dir, MathFloor(g_lot1 * InpAddSize / step) * step, g_dir > 0 ? tk.ask : tk.bid);
   g_added = true;
   EAModify(g_ticket1, be, g_tp);
   string gb = GuardBlock();
   if(gb != "") { Say("SL flyttet til entry, men ikke paafyll: " + gb); return; }
   if(addLot >= SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_MIN))
     {
      bool ok = g_dir > 0 ? trade.Buy(addLot, InpSymNas, 0, be, g_tp, "NY-OD add") : trade.Sell(addLot, InpSymNas, 0, be, g_tp, "NY-OD add");
      PrintFormat("NY-OD: +%.1fR, påfyll %.2f lot %s, SL til entry %.1f", InpAddAtR, addLot, ok ? "OK" : "FEILET", be);
      if(ok)
        {
         ulong pid = trade.ResultOrder(), deal = trade.ResultDeal();
         if(deal > 0 && HistoryDealSelect(deal)) pid = (ulong)HistoryDealGetInteger(deal, DEAL_POSITION_ID);
         double fill = trade.ResultPrice() > 0 ? trade.ResultPrice() : (g_dir > 0 ? tk.ask : tk.bid);
         Known(pid, be, g_tp);
         ReportOpened(pid, g_dir, fill, be, g_tp, addLot, 0, "kind=add");
         Notify(StringFormat("+%.1fR naadd: paafyll %.2f lot, SL flyttet til entry %.1f", InpAddAtR, addLot, be));
        }
     }
  }

int PositionsForMagic()
  {
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(PositionSelectByTicket(t) && PositionGetInteger(POSITION_MAGIC) == InpMagic && PositionGetString(POSITION_SYMBOL) == InpSymNas) n++;
     }
   return n;
  }

void CloseAll(const string why)
  {
   bool any = false;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(!PositionSelectByTicket(t)) continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != InpSymNas) continue;
      trade.PositionClose(t); any = true;
     }
   if(any) { Print("NY-OD: lukket alt (", why, ")"); g_ticket1 = 0; }
   double bal = AccountInfoDouble(ACCOUNT_BALANCE);
   if(bal > GlobalVariableGet(GV_PEAK)) GlobalVariableSet(GV_PEAK, bal);
  }

// Gjenopprett etter restart: finn første posisjon med magic
void RecoverPosition()
  {
   int cnt = 0; ulong first = 0; datetime ft = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(!PositionSelectByTicket(t)) continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != InpSymNas) continue;
      cnt++;
      datetime pt = (datetime)PositionGetInteger(POSITION_TIME);
      if(first == 0 || pt < ft) { first = t; ft = pt; }
     }
   if(first == 0) return;
   PositionSelectByTicket(first);
   g_ticket1 = first;
   g_entry = PositionGetDouble(POSITION_PRICE_OPEN);
   g_tp = PositionGetDouble(POSITION_TP);
   g_dir = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? 1 : -1;
   g_lot1 = PositionGetDouble(POSITION_VOLUME);
   string k = "NYSE_OD_risk_" + IntegerToString((long)first);
   g_risk = GlobalVariableCheck(k) ? GlobalVariableGet(k) : MathAbs(g_tp - g_entry) / InpTP_R;
   g_added = cnt > 1;
   g_state = 3; g_day = NYDate(TimeTradeServer());
   Print("NY-OD: gjenopprettet åpen posisjon ", first);
  }
//+------------------------------------------------------------------+

//+------------------------------------------------------------------+
//| Felles kontovakt (samme regler og flagg som i SMT_X1R.mq5)       |
//+------------------------------------------------------------------+

datetime MakeTime(int y, int m, int d, int h)
  {
   MqlDateTime s; ZeroMemory(s);
   s.year = y; s.mon = m; s.day = d; s.hour = h;
   return StructToTime(s);
  }
int DowOf(datetime t) { MqlDateTime s; TimeToStruct(t, s); return s.day_of_week; }
int YearOf(datetime t) { MqlDateTime s; TimeToStruct(t, s); return s.year; }
datetime NthSunday(int y, int m, int nth, int h)
  {
   datetime d = MakeTime(y, m, 1, h);
   int first = (7 - DowOf(d)) % 7;
   return d + (first + 7 * (nth - 1)) * 86400;
  }
datetime LastSunday(int y, int m, int h)
  {
   int nm = m == 12 ? 1 : m + 1, ny = m == 12 ? y + 1 : y;
   datetime d = MakeTime(ny, nm, 1, h) - 86400;
   return d - DowOf(d) * 86400;
  }
bool USDst(datetime utc) { int y = YearOf(utc); return utc >= NthSunday(y, 3, 2, 7) && utc < NthSunday(y, 11, 1, 6); }
bool EUDst(datetime utc) { int y = YearOf(utc); return utc >= LastSunday(y, 3, 1) && utc < LastSunday(y, 10, 1); }
datetime SrvToUTC(datetime srv)
  {
   // v4.43: alltid servertid = NY + InpServerMinusNY (som resten av EA-en), ikke PC-klokka (feil klokke paa VPS-en)
   if(true)
     {
      datetime nyLocal = srv - InpServerMinusNY * 3600;
      return nyLocal + (USDst(nyLocal + 5 * 3600) ? 4 : 5) * 3600;
     }
   return srv - g_srvOffset;
  }
datetime UTCToSrv(datetime utc) { return true ? utc + InpServerMinusNY * 3600 - (USDst(utc) ? 4 : 5) * 3600 : utc + g_srvOffset; }
datetime PragueDayStartUTC(datetime utc)
  {
   int off = (EUDst(utc) ? 2 : 1) * 3600;
   datetime local = utc + off;
   return local - local % 86400 - off;
  }
void UpdateSrvOffset()
  {
   if(g_tester) return;
   long d = (long)(TimeTradeServer() - TimeGMT());
   g_srvOffset = (int)(MathRound(d / 900.0) * 900);
  }

// Balansen ved starten av FTMO-dagen (alle EA-er og manuelle handler teller med)
double DayStartBalance()
  {
   datetime fromSrv = UTCToSrv(PragueDayStartUTC(SrvToUTC(TimeTradeServer())));
   double closed = 0;
   if(HistorySelect(fromSrv, TimeTradeServer() + 86400))
      for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
        {
         ulong d = HistoryDealGetTicket(i);
         long ty = HistoryDealGetInteger(d, DEAL_TYPE);
         if(ty != DEAL_TYPE_BUY && ty != DEAL_TYPE_SELL) continue;
         closed += HistoryDealGetDouble(d, DEAL_PROFIT) + HistoryDealGetDouble(d, DEAL_SWAP) + HistoryDealGetDouble(d, DEAL_COMMISSION);
        }
   return AccountInfoDouble(ACCOUNT_BALANCE) - closed;
  }

string GuardBlock()
  {
   long pragueDay = (long)(PragueDayStartUTC(SrvToUTC(TimeTradeServer())) / 86400);
   if(GlobalVariableCheck(GV_HALTMAX)) return StringFormat("kontostopp: totaltap naadde %.1f %% (sett InpClearMaxHalt=true for aa oppheve)", InpStopMaxPct);
   if(GlobalVariableCheck(GV_HALTDAY) && (long)GlobalVariableGet(GV_HALTDAY) == pragueDay)
      return StringFormat("dagsstopp: dagstapet naadde %.1f %%", InpStopDailyPct);
   return "";
  }

void CloseAllAccount(const string why)
  {
   bool any = false;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk == 0) continue;
      any = true;
      if(!trade.PositionClose(tk)) Print("NY-OD: klarte ikke lukke ", tk, ": ", trade.ResultRetcodeDescription());
     }
   static datetime lastMsg = 0;
   if(any && TimeLocal() - lastMsg > 60) { lastMsg = TimeLocal(); Say("Lukker ALLE posisjoner: " + why); }
   if(any) g_ticket1 = 0;
  }

void Guard()
  {
   if(InpInitialBalance <= 0) return;
   double eq = AccountInfoDouble(ACCOUNT_EQUITY);
   double dayStart = DayStartBalance();
   g_dayLossPct = MathMax(0.0, (dayStart - eq) / InpInitialBalance * 100.0);
   g_totLossPct = MathMax(0.0, (InpInitialBalance - eq) / InpInitialBalance * 100.0);
   long pragueDay = (long)(PragueDayStartUTC(SrvToUTC(TimeTradeServer())) / 86400);
   if(InpStopDailyPct > 0 && g_dayLossPct >= InpStopDailyPct &&
      !(GlobalVariableCheck(GV_HALTDAY) && (long)GlobalVariableGet(GV_HALTDAY) == pragueDay))
     {
      GlobalVariableSet(GV_HALTDAY, (double)pragueDay);
      Say(StringFormat("Dagsstopp: dagens tap %.2f %% (stopp ved %.1f %%). Ingen nye handler foer i morgen.", g_dayLossPct, InpStopDailyPct));
     }
   if(InpStopMaxPct > 0 && g_totLossPct >= InpStopMaxPct && !GlobalVariableCheck(GV_HALTMAX))
     {
      GlobalVariableSet(GV_HALTMAX, 1);
      Say(StringFormat("Kontostopp: totalt tap %.2f %% (stopp ved %.1f %%). Ingen nye handler.", g_totLossPct, InpStopMaxPct));
     }
   bool flat = (InpFlattenDailyPct > 0 && g_dayLossPct >= InpFlattenDailyPct) || (InpFlattenMaxPct > 0 && g_totLossPct >= InpFlattenMaxPct);
   if(flat && PositionsTotal() > 0)
      CloseAllAccount(StringFormat("felles tapsgrense: dag %.2f %%, totalt %.2f %%", g_dayLossPct, g_totLossPct));
  }

//+------------------------------------------------------------------+
//| Render / Telegram (valgfritt). Meldinger legges i kø og sendes   |
//| fra timeren, aldri rundt 09:29-09:33 NY-tid, så en treg Render    |
//| aldri forsinker en entry.                                         |
//+------------------------------------------------------------------+
string   g_queue[];
datetime g_nextNet = 0, g_lastHb = 0;
int      g_netFails = 0;

double LotRisk(double lot, double dist)
  {
   double ts = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_SIZE);
   double tv = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_VALUE_LOSS);
   if(tv <= 0) tv = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_VALUE);
   return ts > 0 ? lot * dist / ts * tv : 0;
  }

string UrlEncode(const string s)
  {
   string out = "";
   uchar bytes[];
   int n = StringToCharArray(s, bytes, 0, WHOLE_ARRAY, CP_UTF8) - 1;
   for(int i = 0; i < n; i++)
     {
      uchar c = bytes[i];
      if((c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '-' || c == '_' || c == '.')
         out += CharToString(c);
      else
         out += StringFormat("%%%02X", c);
     }
   return(out);
  }

void Enqueue(const string url)
  {
   if(StringLen(InpKey) == 0 || MQLInfoInteger(MQL_TESTER)) return;
   int n = ArraySize(g_queue);
   if(n >= 200)
     {
      for(int i = 1; i < n; i++) g_queue[i - 1] = g_queue[i];
      n--;
     }
   ArrayResize(g_queue, n + 1);
   g_queue[n] = url;
  }

void QueuePop()
  {
   int n = ArraySize(g_queue);
   for(int i = 1; i < n; i++) g_queue[i - 1] = g_queue[i];
   ArrayResize(g_queue, MathMax(0, n - 1));
  }

void Notify(const string text)
  {
   Enqueue(InpBaseUrl + "/mt5/event?key=" + UrlEncode(InpKey) + "&strategy=" + UrlEncode(InpStrategyId) + "&text=" + UrlEncode(text));
  }

void Say(const string text) { Print("NY-OD: ", text); Notify(text); }   // logg + Telegram
void Log(const string text) { Print("NY-OD: ", text); }                  // bare MT5-loggen

// extra: ferdige URL-felt, f.eks. "rs_bp=7.2&risk_pct=0.60"
void ReportOpened(ulong pos, int dir, double price, double sl, double tp, double lot, double riskUsd, string extra)
  {
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   Enqueue(InpBaseUrl + "/mt5/opened?key=" + UrlEncode(InpKey) + "&strategy=" + UrlEncode(InpStrategyId) +
           "&symbol=" + UrlEncode(InpSymNas) + "&side=" + (dir > 0 ? "BUY" : "SELL") + "&position=" + IntegerToString((long)pos) +
           "&price=" + DoubleToString(price, dg) + "&sl=" + DoubleToString(sl, dg) + "&tp=" + DoubleToString(tp, dg) +
           "&lot=" + DoubleToString(lot, 2) + "&risk=" + DoubleToString(riskUsd, 2) + "&" + extra);
  }

int HttpCall(const string method, const string url, string &body)
  {
   char data[], result[];
   string headers = "Content-Type: text/plain\r\n", resHeaders;
   ResetLastError();
   int code = WebRequest(method, url, headers, 3000, data, result, resHeaders);
   if(code == -1)
     {
      static datetime lastWarn = 0;
      if(TimeLocal() - lastWarn > 600)
        {
         Print("NY-OD: Render svarer ikke (", GetLastError(), "). Handelen fortsetter. Er URL-en lagt til under Tools > Options > Expert Advisors?");
         lastWarn = TimeLocal();
        }
      return -1;
     }
   body = CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8);
   return code;
  }

void NetFail()
  {
   g_netFails++;
   g_nextNet = TimeLocal() + (int)MathMin(60, 5 * MathPow(2, MathMin(g_netFails - 1, 4)));
  }

void NetPump()
  {
   if(StringLen(InpKey) == 0 || MQLInfoInteger(MQL_TESTER)) return;
   if(TimeLocal() < g_nextNet) return;
   int m = NYMin(TimeTradeServer());
   if(m >= 569 && m <= 573) return;   // rundt open: bare handel, ikke nettverk
   string body;
   for(int k = 0; k < 3 && ArraySize(g_queue) > 0; k++)
     {
      int code = HttpCall("POST", g_queue[0], body);
      if(code == -1 || code >= 500) { NetFail(); return; }
      if(code != 200) Print("NY-OD: Render avviste melding (", code, "): ", body);
      QueuePop();
      g_netFails = 0;
     }
   if(TimeLocal() - g_lastHb < 10) return;
   g_lastHb = TimeLocal();
   string url = InpBaseUrl + "/mt5/heartbeat?key=" + UrlEncode(InpKey) + "&strategy=" + UrlEncode(InpStrategyId) +
                "&account=" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) +
                "&algo=" + ((TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED)) ? "1" : "0") +
                "&vps=" + (TerminalInfoInteger(TERMINAL_VPS) ? "1" : "0") +
                "&balance=" + DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2) +
                "&equity=" + DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2) +
                "&pos=" + IntegerToString(PositionsTotal()) + "&conn=" + (TerminalInfoInteger(TERMINAL_CONNECTED) ? "1" : "0") + "&ver=4.44" + (InpBias ? "&bias=1" : "&bias=0") + (InpNewsBias ? "&nb=1" : "&nb=0");
   int code = HttpCall("GET", url, body);
   if(code == -1 || code >= 500) { NetFail(); return; }
   g_netFails = 0;
   if(code == 200 && StringFind(body, "cmd=close_all") == 0) CloseAll("Render: lukk alt");
   if(code == 200 && InpNewsBias)
     {
      string o = "";
      int k = StringFind(body, "only=");
      if(k >= 0) { o = StringSubstr(body, k + 5); int e = StringFind(o, ";"); if(e >= 0) o = StringSubstr(o, 0, e); }
      if(o != g_newsOnly) Print("NY-OD: nyhets-BIAS -> ", o == "" ? "begge veier" : "bare " + o);
      g_newsOnly = o; g_newsAt = TimeLocal();
     }
  }

// Meld lukkede NYSE-OD-handler (TP/SL/tidsstopp/manuelt) til Render.

//+------------------------------------------------------------------+
//| Manuell flytting av SL/TP: EA-en husker hva den selv satte. Er    |
//| SL/TP paa posisjonen noe annet, er det flyttet for haand, og det  |
//| meldes til Render/Telegram (/mt5/modified).                       |
//+------------------------------------------------------------------+
void Known(ulong pos, double sl, double tp)
  {
   GlobalVariableSet("NYSE_OD_SL_" + IntegerToString((long)pos), sl);
   GlobalVariableSet("NYSE_OD_TP_" + IntegerToString((long)pos), tp);
  }

bool EAModify(ulong pos, double sl, double tp)
  {
   Known(pos, sl, tp);
   return trade.PositionModify(pos, sl, tp);
  }

void ForgetKnown(long pos)
  {
   GlobalVariableDel("NYSE_OD_SL_" + IntegerToString(pos));
   GlobalVariableDel("NYSE_OD_TP_" + IntegerToString(pos));
  }

void CheckManualMod(ulong pos)
  {
   if(pos == 0 || !PositionSelectByTicket(pos)) return;
   if(PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != InpSymNas) return;
   double sl = PositionGetDouble(POSITION_SL), tp = PositionGetDouble(POSITION_TP);
   string ks = "NYSE_OD_SL_" + IntegerToString((long)pos), kt = "NYSE_OD_TP_" + IntegerToString((long)pos);
   if(!GlobalVariableCheck(ks) || !GlobalVariableCheck(kt)) { Known(pos, sl, tp); return; }   // ukjent: start her
   double oldSL = GlobalVariableGet(ks), oldTP = GlobalVariableGet(kt);
   double half = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_SIZE) / 2.0;
   if(MathAbs(sl - oldSL) <= half && MathAbs(tp - oldTP) <= half) return;   // EA-ens egen endring
   Known(pos, sl, tp);
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   PrintFormat("NY-OD: SL/TP flyttet manuelt paa %I64u: SL %.2f -> %.2f, TP %.2f -> %.2f", pos, oldSL, sl, oldTP, tp);
   if(StringLen(InpKey) == 0) return;
   Enqueue(InpBaseUrl + "/mt5/modified?key=" + UrlEncode(InpKey) + "&strategy=" + UrlEncode(InpStrategyId) +
           "&position=" + IntegerToString((long)pos) + "&sl=" + DoubleToString(sl, dg) + "&tp=" + DoubleToString(tp, dg) +
           "&old_sl=" + DoubleToString(oldSL, dg) + "&old_tp=" + DoubleToString(oldTP, dg));
  }

// Posisjonen ble åpnet av denne EA-en (åpnings-dealen har vår magic)
bool OwnPosition(const long posId)
  {
   if(posId <= 0 || !HistorySelectByPosition(posId)) return false;
   for(int i = 0; i < HistoryDealsTotal(); i++)
     {
      ulong d = HistoryDealGetTicket(i);
      if(HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN && HistoryDealGetInteger(d, DEAL_MAGIC) == InpMagic) return true;
     }
   return false;
  }

void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
  {
   if(trans.type == TRADE_TRANSACTION_POSITION) { CheckManualMod(trans.position); return; }
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0) return;
   if(!HistoryDealSelect(trans.deal)) return;
   if(HistoryDealGetInteger(trans.deal, DEAL_MAGIC) != InpMagic)
     {
      // Lukket for hånd i MT5 (MC): lukke-dealen har magic 0. Sjekk magic på åpningen av posisjonen.
      if(!OwnPosition(HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID))) return;
      if(!HistoryDealSelect(trans.deal)) return;
     }
   long entry = HistoryDealGetInteger(trans.deal, DEAL_ENTRY);
   if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY) return;
   long posId = HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID);
   ForgetKnown(posId);
   double price = HistoryDealGetDouble(trans.deal, DEAL_PRICE);
   double profit = HistoryDealGetDouble(trans.deal, DEAL_PROFIT) + HistoryDealGetDouble(trans.deal, DEAL_SWAP) +
                   HistoryDealGetDouble(trans.deal, DEAL_COMMISSION);
   long rc = HistoryDealGetInteger(trans.deal, DEAL_REASON);
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   if(HistorySelectByPosition(posId))
      for(int i = 0; i < HistoryDealsTotal(); i++)
        {
         ulong d = HistoryDealGetTicket(i);
         if(HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN) profit += HistoryDealGetDouble(d, DEAL_COMMISSION);
        }
   string reason = "OTHER";
   if(rc == DEAL_REASON_TP) reason = "TP";
   else if(rc == DEAL_REASON_SL) reason = "SL";
   else if(rc == DEAL_REASON_SO) reason = "SO";
   else if(rc == DEAL_REASON_EXPERT) reason = "EA";
   else if(rc == DEAL_REASON_CLIENT || rc == DEAL_REASON_MOBILE || rc == DEAL_REASON_WEB) reason = "MANUAL";
   Enqueue(InpBaseUrl + "/mt5/closed?key=" + UrlEncode(InpKey) + "&id=&price=" + DoubleToString(price, dg) +
           "&profit=" + DoubleToString(profit, 2) + "&reason=" + reason + "&position=" + IntegerToString(posId));
  }
//+------------------------------------------------------------------+

// Si fra til Render at EA-en stopper, med grunnen fra MT5 (fjernet, MT5 lukket, konto byttet ...).
void SendBye(const int reason)
  {
   if(StringLen(InpKey) == 0 || MQLInfoInteger(MQL_TESTER)) return;
   string url = InpBaseUrl + "/mt5/bye?key=" + UrlEncode(InpKey) + "&strategy=" + UrlEncode(InpStrategyId) +
                "&reason=" + IntegerToString(reason);
   char d[], r[];
   string h;
   WebRequest("POST", url, "Content-Type: text/plain\r\n", 1500, d, r, h);
  }
