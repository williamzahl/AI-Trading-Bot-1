//+------------------------------------------------------------------+
//| SMT_EMA.mq5  (v3.59)                                             |
//| SMT-X1R som frittstaaende EA. Finner SMT-divergens NAS100/US500  |
//| paa 1M selv i MT5 og handler NAS100 uten TradingView.            |
//|                                                                  |
//| Reglene er portert linje for linje fra pine/SMT-X1R.pine:        |
//|  - 1M pivot 3, major swing (24 bars), ikke midt i range (144/40%)|
//|  - med-trend-swing: pullback >= 1 ATR (12 bars foer swingen)     |
//|  - parvise pivoter NAS/US500 (toleranse 1 bar), sweep-referanser |
//|    (maks 100 bars gamle), segmentet mellom swing og sweep maa    |
//|    vaere fritt paa begge markeder                                |
//|  - styrke >= 60 %, sweep >= 2 ticks og >= 0,05 ATR, swing >= 1 ATR|
//|  - magnet: hopp over hvis et uberoert noekkelnivaa ligger         |
//|    < 0,5 ATR bak SMT-en (PDH/PDL, Asia, London, NY, sesjon, dag) |
//|  - bare med trenden: NAS100 close over/under EMA200 (1M)          |
//|  - ingen signaler 16:55-18:15 New York-tid                        |
//|  - nullstilling ved pause i feeden (>= 15 min)                    |
//|  - entry paa close av 1M-candlen, SL = SMT-nivaa -/+ 0,25 ATR,    |
//|    minst 0,25 % av prisen, TP 3R, maks 24 t                       |
//|  - v3.20: trailing SL fra +2R, 1,5R bak beste pris (lukkede 1M- |
//|    barer). Backtest des. 2021-nov. 2026: +434R / maks DD 29R mot |
//|    +310R / 47R med TP 2,5R uten trailing.                        |
//|  - v3.30: InpMgmt velger én av 5 risikokontroller (trade mgmt):  |
//|    1 Av (fast SL/TP 3R), 2 Trail 2R/1,5R TP 3R (standard),       |
//|    3 Trail 3R/1R uten TP, 4 Trail 2,5R/1R uten TP,               |
//|    5 BE ved +2R, TP 5R. Valget meldes til Render (/strategier).  |
//|  - v3.40: melder SL/TP som er flyttet manuelt til Telegram.      |
//|  - v3.41: bruker faktisk fyllpris (SL/TP og risiko stemmer).     |
//|  - v3.50: A/B/C-oppsett (SMT-bias 4 t, 1H-sone), valgfri risiko.  |
//|  - v3.51: London-oekta (02-08 NY) teller som C (SMT-EMA-2.0).     |
//|  - v3.52: nytt navn SMT-EMA (tidligere SMT-X1R), samme regler.    |
//|  - v3.53: melder A/B/C av/på til Render (vises i /status).        |
//|  - v3.54: melder også lukking gjort for hånd i MT5 (MC) til Render. |
//|  - v3.57: nyhets-BIAS (InpNewsBias = true, konto 3): Render sier  |
//|    i heartbeat-svaret only=long/short. Signal mot BIAS hoppes     |
//|    over. NEUTRAL, utdatert (>10 min) eller ingen svar = begge.    |
//|  - v3.55: SMT-EMA-4 = SMT-EMA-2 + ATR-risiko (InpATRRisk = true). |
//|    Forhold = ATR(14) paa H1 (snitt av true range, siste hele time |
//|    foer signal-candlen) / median av ATR siste 480 H1-barer.       |
//|    Forhold <= 1,1: risiko x 0,5. Ellers x 1,25. Entry 15:00-17:59 |
//|    norsk tid: alltid x 1,25. Ganges med A/B/C. Backtest 2021-26:  |
//|    +199 % mot +154 % (SMT-EMA-2), samme handler, samme snittrisiko.|
//|  - én handel om gangen, maks 3 tapende handler per dag            |
//|    (dag = 23:00-23:00 norsk vintertid, 22:00 UTC som i Pine)      |
//| Risiko (v3.10): InpChallenge = true  -> 0,5 % (fase 1 og 2)       |
//|                 InpChallenge = false -> 0,3 % (funded)            |
//| Felles kontovakt med NYSE-OD (samme konto): ingen nye handler ved |
//|  4 % dagstap / 9 % totaltap paa equity, lukk ALT ved 4,5 % / 9,5 %|
//|  (FTMO-dag = midnatt Praha-tid). Stoppflaggene deles mellom EA-ene|
//|  via globale variabler FTMO_GUARD_*, saa stopper én, stopper begge.|
//| Render (valgfritt): melder status og handler til Telegram. Handel |
//| skjer ALLTID her i MT5, ogsaa naar Render er nede.                |
//|                                                                  |
//| Oppsett: Tools > Options > Expert Advisors > Allow WebRequest for |
//|   https://smt-webhook-4dgq.onrender.com                          |
//+------------------------------------------------------------------+
#property copyright "SMT-EMA"
#property description "SMT-EMA v3.59 (tidligere SMT-X1R): SMT NAS100/US500 paa 1M, handler selv i MT5. Challenge-bryter og felles kontovakt med NY-OD. Magic 26113001."
#property version   "3.59"
#property strict

#include <Trade/Trade.mqh>

// Risikokontroll: 5 faste valg fra backtesten des. 2021-nov. 2026 (168 varianter).
// Tall: 5 aar sum R / maks DD  ·  siste 12 mnd sum R / maks DD
enum MgmtMode
  {
   MGMT_OFF    = 0, // 1) Av: fast SL og TP 3R (+361R/48 · +94R/26)
   MGMT_TRAIL2 = 1, // 2) Trail fra +2R, 1,5R bak, TP 3R (+434R/29 · +80R/22)
   MGMT_TRAIL3 = 2, // 3) Trail fra +3R, 1R bak, ingen TP (+465R/43 · +94R/22)
   MGMT_TRAIL25= 3, // 4) Trail fra +2,5R, 1R bak, ingen TP (+430R/40 · +98R/22)
   MGMT_BE2TP5 = 4  // 5) BE ved +2R, TP 5R (+439R/42 · +100R/27)
  };

input group "Symboler"
input string InpSymNas        = "US100.cash";  // NAS100-symbol (handles)
input string InpSymSpx        = "US500.cash";  // US500-symbol (sammenlignes)

input group "SMT-deteksjon (som SMT-EMA-1.pine)"
input int    InpPivot         = 3;      // Pivot (1M bars paa hver side)
input int    InpMajorBars     = 24;     // Major swing: laveste/hoeyeste av siste N bars
input double InpMinSwingATR   = 1.0;    // Major swing: min bevegelse bort fra nivaaet (x ATR)
input int    InpTolBars       = 1;      // Toleranse for parvise pivoter (bars)
input int    InpMaxDistBars   = 100;    // Maks avstand fra swing (bars)
input double InpMinStrength   = 60.0;   // Min SMT-styrke (%) i selve deteksjonen (Pine: 60)
input double InpTradeMinStrength = 60.0; // Min styrke for aa handle (%)
input int    InpMinTicks      = 2;      // Min sweep i ticks
input double InpMinSweepATR   = 0.05;   // Min sweep forbi nivaaet (x ATR)
input int    InpRangeBars     = 144;    // Ikke midt i range: vindu (bars)
input double InpRangeEdgePct  = 40.0;   // Ikke midt i range: swing i ytterste % av rangen
input double InpMagnetATR     = 0.5;    // Hopp over hvis uberoert noekkelnivaa innen (x ATR)
input int    InpTrendLB       = 12;     // Med-trend-swing: pullback-vindu (bars)
input double InpPullbackATR   = 1.0;    // Med-trend-swing: min pullback (x ATR)
input int    InpEmaLen        = 200;    // Trend: EMA-lengde (NAS100 close vs EMA)
input int    InpGapMin        = 15;     // Pause i feeden som nullstiller (min)
input string InpBlockNY       = "1655-1815"; // Ingen signaler i dette vinduet (New York-tid)

input group "Handel"
input MgmtMode InpMgmt        = MGMT_TRAIL2; // Risikokontroll (trade management)
input double InpBufATR        = 0.25;   // SL-buffer bak SMT-nivaaet (x ATR)
input double InpMinSLPct      = 0.25;   // Min SL-avstand (% av pris)
input double InpMinSLPts      = 0.0;    // Min SL-avstand (punkter)
input int    InpMaxLossesDay  = 3;      // Maks tapende handler per dag (0 = av)
input int    InpMaxHoldMin    = 1440;   // Maks tid i handel (min)
input bool   InpChallenge     = true;   // Challenge (fase 1/2) = true, funded = false
input double InpRiskChallenge = 0.5;    // Risiko per handel i challenge (% av balansen)
input double InpRiskFunded    = 0.3;    // Risiko per handel naar funded (% av balansen)
input double InpMaxLot        = 20.0;   // Maks lot
input double InpMaxSLPctSkip  = 1.0;    // Ekstra: hopp over hvis SL er lenger unna enn % av pris (0 = av)
input double InpMaxSpreadPts  = 8.0;    // Ekstra: hopp over hvis spread > punkter (0 = av)
input int    InpMaxSignalAgeSec = 90;   // Bare handle signaler som er ferskere enn dette (sek)
input long   InpMagic         = 26113001; // Magic number (samme som x1r i strategies.yaml)
input int    InpSlippagePts   = 300;    // Maks slippage (points)

input group "Felles kontovakt (deles med NYSE-OD paa samme konto)"
input double InpInitialBalance = 50000; // Startbalanse (FTMO 50k)
input double InpStopDailyPct   = 4.0;   // Ingen nye handler ved dagstap % (0 = av)
input double InpStopMaxPct     = 9.0;   // Ingen nye handler ved totaltap % (0 = av)
input double InpFlattenDailyPct = 4.5;  // Lukk ALT ved dagstap % (0 = av)
input double InpFlattenMaxPct  = 9.5;   // Lukk ALT ved totaltap % (0 = av)
input bool   InpClearMaxHalt   = false; // Sett til true én gang for aa oppheve kontostopp (totaltap)

input group "Render / Telegram (valgfritt)"
input string InpBaseUrl       = "https://smt-webhook-4dgq.onrender.com"; // Render-adresse
input string InpKey           = "";     // EA-noekkel (EA_KEY_FTMO1 i Render). Tom = ingen rapportering
input bool   InpReportManual  = true;   // Meld handler du tar for haand i MT5 (magic 0) til Telegram som «Manuelt»
input string InpStrategyId    = "x1r";  // Strategi-id i strategies.yaml
input int    InpHeartbeatSec  = 5;      // Status til Render hvert N sek
input int    InpHttpTimeoutMs = 3000;   // Maks ventetid paa Render (ms)
input bool   InpObeyRender    = true;   // Foelg pause/stopp og "lukk alt" fra Render naar den svarer
input bool   InpNewsBias      = false;  // Bare handle i retning av nyhets-BIAS fra Render (konto 3)

input group "A/B/C-risiko (test paa konto 4)"
input bool   InpABC           = false;  // Juster risiko etter oppsett A/B/C (false = lik risiko som foer)
input double InpMultA         = 1.5;    // A: SMT-bias, ikke 1H-sone, ikke London (x risiko)
input double InpMultB         = 1.0;    // B: resten (x risiko)
input double InpMultC         = 0.5;    // C: i 1H-sone eller i London-oekta (x risiko)
input int    InpBiasHours     = 4;      // SMT-bias: SMT i samme retning siste N timer
input int    InpZoneDays      = 5;      // 1H-sone: swinger fra siste N dager (wick til body)
input string InpLondonC       = "0200-0800"; // London-oekta (New York-tid) som teller som C. Tom = av

input group "ATR-risiko (SMT-EMA-4)"
input bool   InpATRRisk       = false;  // SMT-EMA-4: juster risiko etter H1-ATR (false = som SMT-EMA-2)
input int    InpAtrLen        = 14;     // ATR-lengde (H1-barer, enkelt snitt av true range)
input int    InpAtrMedBars    = 480;    // Median av ATR over siste N H1-barer (ca. 20 dager)
input double InpAtrThresh     = 1.1;    // Grense: ATR / median. Over = urolig marked
input double InpAtrLowMult    = 0.5;    // Risiko x naar forholdet er <= grensen
input double InpAtrHighMult   = 1.25;   // Risiko x naar forholdet er over grensen
input string InpAtrFullOslo   = "1500-1800"; // Norsk tid (entry) der faktoren alltid er "over". Tom = av

input group "Diverse"
input int    InpWarmupBars    = 6000;   // Historikk som leses inn ved start (1M bars)
input int    InpCloseGraceSec = 2;      // Sek etter minuttskiftet foer baren regnes som lukket
input bool   InpSrvNY7        = true;   // Servertid = New York + 7 t (FTMO og Pepperstone). false = bruk PC-klokka (TimeGMT)
input bool   InpVerbose       = false;  // Logg alle SMT-er (ogsaa de som ikke handles)

#define BUFN 512
#define NA   EMPTY_VALUE
const string VER = "3.59";
double RiskPct() { return InpChallenge ? InpRiskChallenge : InpRiskFunded; }

// Tallene bak InpMgmt. g_rr = 0 betyr ingen TP (handelen lukkes av SL eller maks tid).
double g_rr = 3.0, g_be = 0, g_trStart = 2.0, g_trDist = 1.5;
string g_mgmt = "trail2";
void ApplyMgmt()
  {
   g_rr = 3.0; g_be = 0; g_trStart = 0; g_trDist = 0;
   switch(InpMgmt)
     {
      case MGMT_OFF:     g_mgmt = "off"; break;
      case MGMT_TRAIL2:  g_mgmt = "trail2"; g_trStart = 2.0; g_trDist = 1.5; break;
      case MGMT_TRAIL3:  g_mgmt = "trail3"; g_rr = 0; g_trStart = 3.0; g_trDist = 1.0; break;
      case MGMT_TRAIL25: g_mgmt = "trail25"; g_rr = 0; g_trStart = 2.5; g_trDist = 1.0; break;
      case MGMT_BE2TP5:  g_mgmt = "be2tp5"; g_rr = 5.0; g_be = 2.0; break;
     }
  }
double TPPrice(const bool b, const double from, const double risk, const int dg)
  {
   if(g_rr <= 0) return 0;
   return NormalizeDouble(b ? from + g_rr * risk : from - g_rr * risk, dg);
  }

bool IsNA(const double x) { return x == NA; }

//+------------------------------------------------------------------+
//| Tid: servertid -> UTC -> New York / Praha                        |
//+------------------------------------------------------------------+
int g_srvOffset = 0;            // servertid - UTC (sek)
bool g_tester = false;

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
   int dow = DowOf(d);
   int first = (7 - dow) % 7;
   return d + (first + 7 * (nth - 1)) * 86400;
  }
datetime LastSunday(int y, int m, int h)
  {
   int nm = m == 12 ? 1 : m + 1, ny = m == 12 ? y + 1 : y;
   datetime d = MakeTime(ny, nm, 1, h) - 86400;
   return d - DowOf(d) * 86400;
  }
bool USDst(datetime utc)
  {
   int y = YearOf(utc);
   return utc >= NthSunday(y, 3, 2, 7) && utc < NthSunday(y, 11, 1, 6);
  }
bool EUDst(datetime utc)
  {
   int y = YearOf(utc);
   return utc >= LastSunday(y, 3, 1) && utc < LastSunday(y, 10, 1);
  }
datetime SrvToUTC(datetime srv)
  {
   // v3.58: FTMO og Pepperstone kjoerer servertid = New York + 7 t (GMT+2/+3 med USA-sommertid).
   // Brukes som standard, saa feil klokke/tidssone paa PC-en (VPS) ikke flytter London, 15-18 og dagsskiftet.
   if(g_tester || InpSrvNY7)
     {
      // Strategy Tester har ingen ekte UTC: anta servertid = New York + 7 t (FTMO/Pepperstone)
      datetime nyLocal = srv - 7 * 3600;
      return nyLocal + (USDst(nyLocal + 5 * 3600) ? 4 : 5) * 3600;
     }
   return srv - g_srvOffset;
  }
datetime SrvToUTCNY7(datetime srv)
  {
   datetime nyLocal = srv - 7 * 3600;
   return nyLocal + (USDst(nyLocal + 5 * 3600) ? 4 : 5) * 3600;
  }
datetime UTCToSrv(datetime utc) { return g_tester || InpSrvNY7 ? utc + 7 * 3600 - (USDst(utc) ? 4 : 5) * 3600 : utc + g_srvOffset; }
int NYMinute(datetime utc)
  {
   MqlDateTime s; TimeToStruct(utc - (USDst(utc) ? 4 : 5) * 3600, s);
   return s.hour * 60 + s.min;
  }
long DayKey(datetime utc) { return (long)MathFloor(((double)utc - 22.0 * 3600.0) / 86400.0); }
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
   // Varsle én gang hvis PC-klokka ikke stemmer med servertid = NY + 7 t (feil klokke eller tidssone paa PC-en)
   static bool warned = false;
   datetime srv = TimeTradeServer();
   long conv = (long)(srv - SrvToUTCNY7(srv));
   if(!warned && MathAbs(conv - g_srvOffset) > 1800)
     {
      warned = true;
      string m = StringFormat("PC-klokka ser feil ut: servertid %s, PC sier UTC %s (avvik %.1f t). %s",
                              TimeToString(srv, TIME_MINUTES), TimeToString(TimeGMT(), TIME_MINUTES),
                              (conv - g_srvOffset) / 3600.0,
                              InpSrvNY7 ? "EA-en bruker servertid = NY + 7 t, saa London/15-18 er riktige. Rett klokka i Windows likevel."
                                        : "London/15-18 blir feil! Rett klokka i Windows eller sett InpSrvNY7 = true.");
      Print("SMT-EMA: ", m);
      Notify(m);
     }
  }
int g_blockStart = 16 * 60 + 55, g_blockEnd = 18 * 60 + 15;
bool InBlock(datetime utc)
  {
   int m = NYMinute(utc);
   return g_blockStart <= g_blockEnd ? (m >= g_blockStart && m < g_blockEnd) : (m >= g_blockStart || m < g_blockEnd);
  }

//+------------------------------------------------------------------+
//| Indikatorverdier per symbol paa symbolets egne 1M-bars           |
//| (Pine f_sourceBundle)                                            |
//+------------------------------------------------------------------+
struct Bundle
  {
   datetime          t;
   double            h, l, c, ph, pl, atr, A1, A2, B1, B2;
   int               tdir;
  };

void Nearest2(double &b1, double &b2, const double level, const double ref, const bool above)
  {
   if(IsNA(level)) return;
   if(!(above ? level > ref : level < ref)) return;
   if(IsNA(b1) || (above ? level < b1 : level > b1)) { b2 = b1; b1 = level; }
   else if(level != b1 && (IsNA(b2) || (above ? level < b2 : level > b2))) b2 = level;
  }

class CFeat
  {
public:
   double            H[BUFN], L[BUFN], C[BUFN];
   int               n;
   double            ema, emaSum, atr, trSum, prevC;
   int               sid;
   double            sH, sL, dH, dL, pdH, pdL, aH, aL, lH, lL, yH, yL;
   datetime          lastT;

   void              Reset()
     {
      n = 0; ema = NA; emaSum = 0; atr = NA; trSum = 0; prevC = NA; sid = -1; lastT = 0;
      sH = sL = dH = dL = pdH = pdL = aH = aL = lH = lL = yH = yL = NA;
     }
   double            Hb(int b) { return H[(n - 1 - b) % BUFN]; }
   double            Lb(int b) { return L[(n - 1 - b) % BUFN]; }
   double            MaxH(int a, int b) { double m = -DBL_MAX; for(int k = a; k <= b; k++) m = MathMax(m, Hb(k)); return m; }
   double            MinL(int a, int b) { double m = DBL_MAX; for(int k = a; k <= b; k++) m = MathMin(m, Lb(k)); return m; }

   void              Add(const MqlRates &r, const int nymin, Bundle &o)
     {
      int i = n % BUFN;
      H[i] = r.high; L[i] = r.low; C[i] = r.close; n++;
      lastT = r.time;
      double tr = IsNA(prevC) ? r.high - r.low : MathMax(r.high - r.low, MathMax(MathAbs(r.high - prevC), MathAbs(r.low - prevC)));
      if(n <= 14) { trSum += tr; atr = (n == 14) ? trSum / 14.0 : NA; }
      else atr = (atr * 13.0 + tr) / 14.0;
      if(n <= InpEmaLen) { emaSum += r.close; ema = (n == InpEmaLen) ? emaSum / InpEmaLen : NA; }
      else { double a = 2.0 / (InpEmaLen + 1.0); ema = a * r.close + (1.0 - a) * ema; }
      prevC = r.close;
      int tdir = IsNA(ema) ? 0 : (r.close > ema ? 1 : (r.close < ema ? -1 : 0));
      // Pivoter (ta.pivothigh/low(P,P)): strengt paa venstre side, >= paa hoeyre
      int P = InpPivot;
      double ph = NA, pl = NA;
      if(n - 1 >= 2 * P)
        {
         double hk = Hb(P), lk = Lb(P);
         if(hk > MaxH(P + 1, 2 * P) && hk >= MaxH(0, P - 1)) ph = hk;
         if(lk < MinL(P + 1, 2 * P) && lk <= MinL(0, P - 1)) pl = lk;
        }
      int W = P + InpMajorBars + 1;
      double mL = n >= W ? MinL(0, W - 1) : NA, mH = n >= W ? MaxH(0, W - 1) : NA;
      double preL = n >= P + 1 + InpTrendLB ? MinL(P + 1, P + InpTrendLB) : NA;
      double preH = n >= P + 1 + InpTrendLB ? MaxH(P + 1, P + InpTrendLB) : NA;
      bool lowWT = tdir == 1, highWT = tdir == -1;
      if(!IsNA(pl))
        {
         if(lowWT)
           {
            if(InpPullbackATR > 0 && (IsNA(preH) || IsNA(atr) || preH - pl < InpPullbackATR * atr)) pl = NA;
           }
         else if(InpMajorBars > 0 && !IsNA(mL) && pl > mL) pl = NA;
        }
      if(!IsNA(ph))
        {
         if(highWT)
           {
            if(InpPullbackATR > 0 && (IsNA(preL) || IsNA(atr) || ph - preL < InpPullbackATR * atr)) ph = NA;
           }
         else if(InpMajorBars > 0 && !IsNA(mH) && ph < mH) ph = NA;
        }
      int RB = MathMax(1, InpRangeBars);
      if(InpRangeBars > 0 && InpRangeEdgePct < 100 && n >= RB)
        {
         double rT = MaxH(0, RB - 1), rB = MinL(0, RB - 1), rs = rT - rB;
         double e = 1.0 - InpRangeEdgePct / 100.0;
         if(rs > 0)
           {
            if(!highWT && !IsNA(ph) && (ph - rB) / rs < e) ph = NA;
            if(!lowWT && !IsNA(pl) && (rT - pl) / rs < e) pl = NA;
           }
        }
      // Noekkelnivaaer paa New York-klokka. Handelsdagen starter med Asia (18:00 NY).
      int sn = (nymin >= 18 * 60 || nymin < 2 * 60) ? 0 : (nymin < 8 * 60 + 30 ? 1 : 2);
      if(sn != sid)
        {
         if(sid == 0) { aH = sH; aL = sL; }
         else if(sid == 1) { lH = sH; lL = sL; }
         else if(sid == 2) { yH = sH; yL = sL; }
         if(sn == 0) { pdH = dH; pdL = dL; dH = NA; dL = NA; }
         sid = sn; sH = NA; sL = NA;
        }
      double hi = r.high, lo = r.low;
      if(!IsNA(pdH) && hi > pdH) pdH = NA;
      if(!IsNA(pdL) && lo < pdL) pdL = NA;
      if(!IsNA(aH) && hi > aH) aH = NA;
      if(!IsNA(aL) && lo < aL) aL = NA;
      if(!IsNA(lH) && hi > lH) lH = NA;
      if(!IsNA(lL) && lo < lL) lL = NA;
      if(!IsNA(yH) && hi > yH) yH = NA;
      if(!IsNA(yL) && lo < yL) yL = NA;
      double a1 = NA, a2 = NA, b1 = NA, b2 = NA;
      Nearest2(a1, a2, pdH, hi, true); Nearest2(a1, a2, aH, hi, true); Nearest2(a1, a2, lH, hi, true);
      Nearest2(a1, a2, yH, hi, true); Nearest2(a1, a2, sH, hi, true); Nearest2(a1, a2, dH, hi, true);
      Nearest2(b1, b2, pdL, lo, false); Nearest2(b1, b2, aL, lo, false); Nearest2(b1, b2, lL, lo, false);
      Nearest2(b1, b2, yL, lo, false); Nearest2(b1, b2, sL, lo, false); Nearest2(b1, b2, dL, lo, false);
      sH = IsNA(sH) ? hi : MathMax(sH, hi); sL = IsNA(sL) ? lo : MathMin(sL, lo);
      dH = IsNA(dH) ? hi : MathMax(dH, hi); dL = IsNA(dL) ? lo : MathMin(dL, lo);

      o.t = r.time; o.h = r.high; o.l = r.low; o.c = r.close; o.ph = ph; o.pl = pl; o.atr = atr;
      o.tdir = tdir; o.A1 = a1; o.A2 = a2; o.B1 = b1; o.B2 = b2;
     }
  };

//+------------------------------------------------------------------+
//| SMT-motor (Pine: pivot-koeer, sweep-referanser, evaluering)      |
//+------------------------------------------------------------------+
struct Piv { datetime t; double p; };
struct Cdl { datetime t; double h, l; };
struct Ref { datetime nt; double np; datetime st; double sp; datetime act; bool nT, sT, div; };
struct Sig { bool bull; datetime t; double price, level, atr, strength; bool nasSw; };

template<typename T> void Shift(T &a[]) { int n = ArraySize(a); for(int i = 1; i < n; i++) a[i - 1] = a[i]; ArrayResize(a, MathMax(0, n - 1)); }
template<typename T> void RemoveAt(T &a[], int k) { int n = ArraySize(a); for(int i = k + 1; i < n; i++) a[i - 1] = a[i]; ArrayResize(a, n - 1); }
template<typename T> void Push(T &a[], const T &x, int cap) { int n = ArraySize(a); ArrayResize(a, n + 1); a[n] = x; while(ArraySize(a) > cap) Shift(a); }

class CEngine
  {
public:
   datetime          lastClose, lastBreak;
   Piv               qNH[], qSH[], qNL[], qSL[];
   datetime          lastNH, lastSH, lastNL, lastSL;
   Ref               rH[], rL[];
   Cdl               nc[], sc[];
   double            nTick, sTick;

   void              Reset()
     {
      lastClose = 0; lastBreak = 0; lastNH = lastSH = lastNL = lastSL = 0;
      ArrayResize(qNH, 0); ArrayResize(qSH, 0); ArrayResize(qNL, 0); ArrayResize(qSL, 0);
      ArrayResize(rH, 0); ArrayResize(rL, 0); ArrayResize(nc, 0); ArrayResize(sc, 0);
     }
   int               Cap() { return InpMaxDistBars + 2 * InpTolBars + InpPivot + 3; }

   bool              ExtAfter(Cdl &cs[], datetime after, bool high, datetime &bt, double &bp)
     {
      bool f = false;
      for(int i = 0; i < ArraySize(cs); i++)
         if(cs[i].t > after)
           {
            double p = high ? cs[i].h : cs[i].l;
            if(!f || (high ? p > bp : p < bp)) { bp = p; bt = cs[i].t; f = true; }
           }
      return f;
     }
   bool              CPrice(Cdl &cs[], datetime at, bool high, double &p)
     {
      for(int i = ArraySize(cs) - 1; i >= 0; i--)
        {
         if(cs[i].t == at) { p = high ? cs[i].h : cs[i].l; return true; }
         if(cs[i].t < at) return false;
        }
      return false;
     }
   bool              SegClear(Cdl &cs[], datetime st, double sp, datetime et, double ep, bool high)
     {
      int n = ArraySize(cs);
      if(!(et > st) || n == 0) return false;
      if(cs[0].t > st || cs[n - 1].t < et) return false;
      bool sf = false, ef = false;
      for(int i = 0; i < n; i++)
        {
         datetime t = cs[i].t;
         if(t > et) break;
         if(t == st) sf = high ? cs[i].h == sp : cs[i].l == sp;
         if(t == et) ef = high ? cs[i].h == ep : cs[i].l == ep;
         if(t > st && t < et)
           {
            double fo = (double)(t - st) / (double)(et - st), fc = (double)(t + 60 - st) / (double)(et - st);
            double a = sp + (ep - sp) * fo, b = sp + (ep - sp) * fc;
            if(high && cs[i].h >= MathMin(a, b)) return false;
            if(!high && cs[i].l <= MathMax(a, b)) return false;
           }
        }
      return sf && ef;
     }
   bool              Match(Piv &nq[], Piv &sq[], datetime now, Piv &mn, Piv &ms)
     {
      int tol = InpTolBars * 60, age = (InpTolBars + InpPivot + 1) * 60;
      while(true)
        {
         if(ArraySize(nq) > 0 && ArraySize(sq) > 0)
           {
            if(MathAbs((long)(nq[0].t - sq[0].t)) <= tol) { mn = nq[0]; ms = sq[0]; Shift(nq); Shift(sq); return true; }
            else if(nq[0].t < sq[0].t) Shift(nq);
            else Shift(sq);
           }
         else
           {
            bool rem = false;
            if(ArraySize(nq) > 0 && now > nq[0].t + age) { Shift(nq); rem = true; }
            if(ArraySize(sq) > 0 && now > sq[0].t + age) { Shift(sq); rem = true; }
            if(!rem) return false;
           }
        }
      return false;
     }

   // Pine f_evaluateSweeps. Returnerer true og fyller ut ved bekreftet SMT.
   bool              Evaluate(Ref &refs[], bool high, datetime t, datetime tc, double nNowX, double sNowX,
                              double nATR, double sATR, double m1, double m2,
                              Ref &bestRef, datetime &bestSw, double &bestNEnd, bool &bestNasSw, double &bestStr)
     {
      bool found = false; double best = 0;
      int i = 0;
      while(i < ArraySize(refs))
        {
         refs[i].div = false;
         bool remove = false;
         if(t - (refs[i].nt > refs[i].st ? refs[i].nt : refs[i].st) > InpMaxDistBars * 60) remove = true;
         else
           {
            bool cand = false, nasSw = false; datetime sw = 0;
            if(refs[i].act == tc)
              {
               if(refs[i].nT && refs[i].sT) remove = true;
               else if(refs[i].nT || refs[i].sT)
                 {
                  nasSw = refs[i].nT;
                  double dummy = 0;
                  if(nasSw) cand = ExtAfter(nc, refs[i].nt, high, sw, dummy);
                  else cand = ExtAfter(sc, refs[i].st, high, sw, dummy);
                 }
              }
            else
              {
               bool nNow = high ? nNowX > refs[i].np : nNowX < refs[i].np;
               bool sNow = high ? sNowX > refs[i].sp : sNowX < refs[i].sp;
               refs[i].nT = refs[i].nT || nNow; refs[i].sT = refs[i].sT || sNow;
               if(refs[i].nT && refs[i].sT) remove = true;
               else if(nNow || sNow) { nasSw = nNow; sw = t; cand = true; }
              }
            if(cand)
              {
               refs[i].div = true;
               double nEnd = 0, sEnd = 0;
               bool known = CPrice(nc, sw, high, nEnd) && CPrice(sc, sw, high, sEnd);
               if(known)
                 {
                  double sRef = nasSw ? refs[i].np : refs[i].sp, sEndV = nasSw ? nEnd : sEnd;
                  double hRef = nasSw ? refs[i].sp : refs[i].np, hEnd = nasSw ? sEnd : nEnd;
                  double sD = high ? sEndV - sRef : sRef - sEndV;
                  double hD = high ? hRef - hEnd : hEnd - hRef;
                  bool seg = SegClear(nc, refs[i].nt, refs[i].np, sw, nEnd, high) &&
                             SegClear(sc, refs[i].st, refs[i].sp, sw, sEnd, high);
                  double swA = nasSw ? nATR : sATR, hA = nasSw ? sATR : nATR, tick = nasSw ? nTick : sTick;
                  bool atrOk = !IsNA(swA) && !IsNA(hA) && swA > 0 && hA > 0;
                  double strength = atrOk ? MathMin(100.0, 50.0 * (sD / swA + hD / hA)) : -1;
                  bool tickP = tick > 0 && sD / tick >= InpMinTicks &&
                               (InpMinSweepATR <= 0 || (atrOk && sD >= InpMinSweepATR * swA));
                  bool strP = atrOk && strength >= InpMinStrength;
                  bool swingP = true;
                  if(InpMinSwingATR > 0)
                    {
                     datetime at = 0; double away = 0; bool f;
                     if(nasSw) f = ExtAfter(nc, refs[i].nt, !high, at, away);
                     else f = ExtAfter(sc, refs[i].st, !high, at, away);
                     double awayD = high ? sRef - away : away - sRef;
                     swingP = f && atrOk && awayD >= InpMinSwingATR * swA;
                    }
                  bool magP = true;
                  if(InpMagnetATR > 0 && !IsNA(nATR) && nATR > 0)
                    {
                     double bar = high ? MathMax(nEnd, refs[i].np) : MathMin(nEnd, refs[i].np);
                     double eps = 0.1 * nATR, mag = NA;
                     if(!IsNA(m1) && (high ? m1 > bar + eps : m1 < bar - eps)) mag = m1;
                     else if(!IsNA(m2) && (high ? m2 > bar + eps : m2 < bar - eps)) mag = m2;
                     if(!IsNA(mag)) magP = MathAbs(mag - bar) >= InpMagnetATR * nATR;
                    }
                  if(seg && tickP && strP && swingP && magP)
                    {
                     double rank = refs[i].np;
                     if(!found || (high ? rank > best : rank < best))
                       {
                        found = true; best = rank; bestRef = refs[i]; bestSw = sw; bestNEnd = nEnd;
                        bestNasSw = nasSw; bestStr = strength;
                       }
                    }
                 }
              }
           }
         if(remove) RemoveAt(refs, i);
         else i++;
        }
      if(found)
         for(int k = ArraySize(refs) - 1; k >= 0; k--)
            if(refs[k].div) RemoveAt(refs, k);
      return found;
     }

   // Én lukket, synkron 1M-candle. Gir 0-2 signaler (bearish foerst, som i Pine).
   int               Step(const Bundle &N, const Bundle &S, Sig &out[])
     {
      ArrayResize(out, 0);
      datetime t = N.t, tc = t + 60;
      if(lastClose > 0 && t - lastClose >= InpGapMin * 60)
        {
         lastBreak = t;
         ArrayResize(rH, 0); ArrayResize(rL, 0);
         ArrayResize(qNH, 0); ArrayResize(qSH, 0); ArrayResize(qNL, 0); ArrayResize(qSL, 0);
         ArrayResize(nc, 0); ArrayResize(sc, 0);
        }
      lastClose = tc;
      Cdl a; a.t = t; a.h = N.h; a.l = N.l; Push(nc, a, Cap());
      Cdl b; b.t = t; b.h = S.h; b.l = S.l; Push(sc, b, Cap());
      int qcap = MathMin(32, InpTolBars + InpPivot + 2);
      datetime pt = t - InpPivot * 60;
      Piv p;
      p.t = pt;
      if(!IsNA(N.ph) && lastNH != pt && (lastBreak == 0 || pt >= lastBreak)) { lastNH = pt; p.p = N.ph; Push(qNH, p, qcap); }
      if(!IsNA(S.ph) && lastSH != pt && (lastBreak == 0 || pt >= lastBreak)) { lastSH = pt; p.p = S.ph; Push(qSH, p, qcap); }
      if(!IsNA(N.pl) && lastNL != pt && (lastBreak == 0 || pt >= lastBreak)) { lastNL = pt; p.p = N.pl; Push(qNL, p, qcap); }
      if(!IsNA(S.pl) && lastSL != pt && (lastBreak == 0 || pt >= lastBreak)) { lastSL = pt; p.p = S.pl; Push(qSL, p, qcap); }

      for(int side = 0; side < 2; side++)
        {
         bool high = side == 0;
         Piv mn, ms;
         bool m = high ? Match(qNH, qSH, t, mn, ms) : Match(qNL, qSL, t, mn, ms);
         if(m)
           {
            datetime xt; double ne = 0, se = 0;
            bool fn = ExtAfter(nc, mn.t, high, xt, ne), fs = ExtAfter(sc, ms.t, high, xt, se);
            bool nT = fn && (high ? ne > mn.p : ne < mn.p);
            bool sT = fs && (high ? se > ms.p : se < ms.p);
            if(!(nT && sT))
              {
               Ref r; r.nt = mn.t; r.np = mn.p; r.st = ms.t; r.sp = ms.p; r.act = tc; r.nT = nT; r.sT = sT; r.div = false;
               if(high) Push(rH, r, 32); else Push(rL, r, 32);
              }
           }
         Ref br; datetime bsw = 0; double bnEnd = 0, bstr = 0; bool bnas = false;
         bool f = high ? Evaluate(rH, true, t, tc, N.h, S.h, N.atr, S.atr, N.A1, N.A2, br, bsw, bnEnd, bnas, bstr)
                       : Evaluate(rL, false, t, tc, N.l, S.l, N.atr, S.atr, N.B1, N.B2, br, bsw, bnEnd, bnas, bstr);
         if(!f) continue;
         bool bull = !high;
         bool withTrend = bull ? N.tdir == 1 : N.tdir == -1;
         datetime utc = SrvToUTC(t);
         bool blocked = InBlock(utc);
         if(InpVerbose)
            PrintFormat("SMT-EMA: SMT %s %s styrke %.0f, sweep %s, trend %d%s", bull ? "bullish" : "bearish",
                        TimeToString(t, TIME_DATE | TIME_MINUTES), bstr, bnas ? "NAS" : "US500", N.tdir,
                        blocked ? " (blokkert tidsvindu)" : (withTrend ? "" : " (mot trend, ikke handlet)"));
         if(!withTrend || blocked || bstr < InpTradeMinStrength) continue;
         Sig s; s.bull = bull; s.t = t; s.price = N.c; s.atr = N.atr; s.strength = bstr; s.nasSw = bnas;
         s.level = high ? MathMax(br.np, bnEnd) : MathMin(br.np, bnEnd);
         int k = ArraySize(out); ArrayResize(out, k + 1); out[k] = s;
        }
      return ArraySize(out);
     }
  };

//+------------------------------------------------------------------+
//| Globale objekter og tilstand                                     |
//+------------------------------------------------------------------+
CTrade   trade;
CFeat    g_fn, g_fs;
CEngine  g_eng;
bool     g_warm = false;
datetime g_lastEngT = 0;
datetime g_lastSigT[2] = {0, 0};   // siste SMT-signal per retning [0] = salg, [1] = kjoep (ogsaa de som ikke handles)
datetime g_lastWarmTry = 0;
string   g_queue[];
datetime g_nextNet = 0, g_lastHb = 0;
int      g_netFails = 0;
string   g_renderBlock = "";
string   g_newsOnly = "";      // "long", "short" eller "" (begge) fra siste heartbeat
datetime g_newsAt = 0;
datetime g_renderBlockAt = 0;
string   GV_HALTMAX, GV_HALTDAY;
long     g_lastFlattenDay = -1;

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
   ApplyMgmt();
   g_tester = (bool)MQLInfoInteger(MQL_TESTER);
   if(!SymbolSelect(InpSymNas, true) || !SymbolSelect(InpSymSpx, true))
     {
      Print("SMT-EMA: finner ikke ", InpSymNas, " eller ", InpSymSpx, ". Sjekk symbolnavnene i Market Watch.");
      return(INIT_PARAMETERS_INCORRECT);
     }
   string symWhy;
   if(!SymbolsDiffer(InpSymNas, InpSymSpx, symWhy))
     { Print("SMT-EMA: ", symWhy); Alert("SMT-EMA: ", symWhy); return(INIT_PARAMETERS_INCORRECT); }
   if(StringLen(InpBlockNY) >= 9)
     {
      g_blockStart = (int)StringToInteger(StringSubstr(InpBlockNY, 0, 2)) * 60 + (int)StringToInteger(StringSubstr(InpBlockNY, 2, 2));
      g_blockEnd = (int)StringToInteger(StringSubstr(InpBlockNY, 5, 2)) * 60 + (int)StringToInteger(StringSubstr(InpBlockNY, 7, 2));
     }
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpSlippagePts);
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   // Felles stoppflagg for alle EA-ene paa kontoen (samme navn i NYSE_OpeningDrive.mq5)
   GV_HALTMAX = "FTMO_GUARD_haltmax_" + IntegerToString(login);
   GV_HALTDAY = "FTMO_GUARD_haltday_" + IntegerToString(login);
   // Flytt gamle X1R-flagg (v3.01) over til de felles navnene
   string oldMax = "X1R_haltmax_" + IntegerToString(login), oldDay = "X1R_haltday_" + IntegerToString(login);
   if(GlobalVariableCheck(oldMax)) { GlobalVariableSet(GV_HALTMAX, GlobalVariableGet(oldMax)); GlobalVariableDel(oldMax); }
   if(GlobalVariableCheck(oldDay)) { GlobalVariableSet(GV_HALTDAY, GlobalVariableGet(oldDay)); GlobalVariableDel(oldDay); }
   if(InpClearMaxHalt && GlobalVariableCheck(GV_HALTMAX)) { GlobalVariableDel(GV_HALTMAX); Print("SMT-EMA: kontostopp opphevet (gjelder begge EA-ene)."); }
   g_fn.Reset(); g_fs.Reset(); g_eng.Reset();
   g_eng.nTick = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_SIZE);
   g_eng.sTick = SymbolInfoDouble(InpSymSpx, SYMBOL_TRADE_TICK_SIZE);
   g_warm = false; g_lastEngT = 0;
   EventSetMillisecondTimer(250);
   PrintFormat("SMT-EMA v%s startet. %s mot %s, %s: risiko %.2f %%, risikokontroll %s (TP %.1fR, BE %.1fR, trail %.1fR/%.1fR), magic %I64d.",
               VER, InpSymNas, InpSymSpx, InpChallenge ? "CHALLENGE" : "FUNDED", RiskPct(), g_mgmt, g_rr, g_be,
               g_trStart, g_trDist, InpMagic);
   if(InpATRRisk)
     {
      MqlRates warm[];   // be MT5 laste ned H1-historikken med en gang
      int got = CopyRates(InpSymNas, PERIOD_H1, 0, InpAtrLen + InpAtrMedBars + 5, warm);
      PrintFormat("SMT-EMA-4: %d H1-barer lest inn til ATR-forholdet (trenger %d).", got, InpAtrLen + InpAtrMedBars);
     }
   if(InpATRRisk)
      PrintFormat("SMT-EMA-4: ATR-risiko PAA. ATR(%d) H1 / median %d barer, grense %.2f: x%.2f under, x%.2f over, alltid over %s norsk tid.",
                  InpAtrLen, InpAtrMedBars, InpAtrThresh, InpAtrLowMult, InpAtrHighMult, InpAtrFullOslo);
   if(StringLen(InpKey) == 0) Print("SMT-EMA: InpKey er tom. EA-en handler, men melder ingenting til Render/Telegram.");
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason) { EventKillTimer(); SendBye(reason); }
void OnTick() { Pump(); }
void OnTimer() { Pump(); ManageOpen(); Guard(); NetPump(); }

//+------------------------------------------------------------------+
//| Data: les lukkede 1M-bars for begge symboler og kjoer motoren    |
//+------------------------------------------------------------------+
int CopyClosed(const string sym, datetime after, datetime upto, int count, MqlRates &out[])
  {
   MqlRates r[];
   ArrayResize(out, 0);
   int got = CopyRates(sym, PERIOD_M1, 0, count, r);
   if(got <= 0) return -1;
   for(int i = 0; i < got; i++)
      if(r[i].time > after && r[i].time <= upto)
        {
         int k = ArraySize(out); ArrayResize(out, k + 1); out[k] = r[i];
        }
   return ArraySize(out);
  }

void Feed(MqlRates &nr[], MqlRates &sr[], const bool live)
  {
   int i = 0, j = 0, ni = ArraySize(nr), nj = ArraySize(sr);
   Bundle bn, bs;
   Sig sigs[];
   while(i < ni || j < nj)
     {
      datetime t = (i < ni && (j >= nj || nr[i].time <= sr[j].time)) ? nr[i].time : sr[j].time;
      bool hasN = i < ni && nr[i].time == t, hasS = j < nj && sr[j].time == t;
      int nym = NYMinute(SrvToUTC(t));
      if(hasN) { g_fn.Add(nr[i], nym, bn); i++; }
      if(hasS) { g_fs.Add(sr[j], nym, bs); j++; }
      if(hasN && hasS && t > g_lastEngT)
        {
         g_lastEngT = t;
         int k = g_eng.Step(bn, bs, sigs);
         for(int q = 0; q < k; q++)
           {
            if(live) OnSignal(sigs[q]);
            g_lastSigT[sigs[q].bull ? 1 : 0] = sigs[q].t;   // etterpaa: bias ser bare tidligere signaler
           }
        }
     }
  }

void Pump()
  {
   UpdateSrvOffset();
   datetime now = TimeTradeServer();
   datetime curMin = now - now % 60;
   datetime upto = curMin - 60;
   bool ready = (now - curMin >= InpCloseGraceSec) ||
                (iTime(InpSymNas, PERIOD_M1, 0) > upto && iTime(InpSymSpx, PERIOD_M1, 0) > upto);
   if(!ready) upto -= 60;
   MqlRates nr[], sr[];
   if(!g_warm)
     {
      if(TimeLocal() - g_lastWarmTry < 5) return;
      g_lastWarmTry = TimeLocal();
      int a = CopyClosed(InpSymNas, 0, upto, InpWarmupBars, nr);
      int b = CopyClosed(InpSymSpx, 0, upto, InpWarmupBars, sr);
      if(a < 500 || b < 500)
        {
         PrintFormat("SMT-EMA: venter paa historikk (%s %d bars, %s %d bars)...", InpSymNas, a, InpSymSpx, b);
         return;
        }
      Feed(nr, sr, false);
      g_warm = true;
      string msg = StringFormat("SMT-EMA v%s startet paa konto %d. Leste %d/%d 1M-bars, siste %s. Handler %s. Modus %s, risiko %.2f %%.",
                                VER, AccountInfoInteger(ACCOUNT_LOGIN), a, b, TimeToString(g_lastEngT, TIME_DATE | TIME_MINUTES), InpSymNas,
                                InpChallenge ? "CHALLENGE" : "FUNDED", RiskPct());
      Print(msg);
      Notify(msg);
      return;
     }
   if(upto <= g_fn.lastT && upto <= g_fs.lastT) return;
   datetime from = g_fn.lastT < g_fs.lastT ? g_fn.lastT : g_fs.lastT;
   int need = (int)MathMin((double)InpWarmupBars, (double)((upto - from) / 60 + 5));
   need = MathMax(need, 5);
   int a = CopyClosed(InpSymNas, g_fn.lastT, upto, need, nr);
   int b = CopyClosed(InpSymSpx, g_fs.lastT, upto, need, sr);
   if(a < 0 || b < 0) return;
   if(a == 0 && b == 0) return;
   Feed(nr, sr, true);
  }

//+------------------------------------------------------------------+
//| Handel                                                           |
//+------------------------------------------------------------------+
int PositionsForMagic()
  {
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk > 0 && PositionGetInteger(POSITION_MAGIC) == InpMagic) n++;
     }
   return n;
  }

// Tapende X1R-handler med entry i dagen dk (22:00 UTC-dag, som i Pine).
int LossesForDay(long dk)
  {
   datetime fromSrv = UTCToSrv((datetime)(dk * 86400 + 22 * 3600));
   if(!HistorySelect(fromSrv - 60, TimeTradeServer() + 86400)) return 0;
   ulong ids[]; double pnl[]; bool closed[]; bool inDay[];
   int total = HistoryDealsTotal();
   for(int i = 0; i < total; i++)
     {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0 || HistoryDealGetInteger(d, DEAL_MAGIC) != InpMagic) continue;
      ulong pid = (ulong)HistoryDealGetInteger(d, DEAL_POSITION_ID);
      int k = -1;
      for(int q = 0; q < ArraySize(ids); q++) if(ids[q] == pid) { k = q; break; }
      if(k < 0)
        {
         k = ArraySize(ids);
         ArrayResize(ids, k + 1); ArrayResize(pnl, k + 1); ArrayResize(closed, k + 1); ArrayResize(inDay, k + 1);
         ids[k] = pid; pnl[k] = 0; closed[k] = false; inDay[k] = false;
        }
      long entry = HistoryDealGetInteger(d, DEAL_ENTRY);
      pnl[k] += HistoryDealGetDouble(d, DEAL_PROFIT) + HistoryDealGetDouble(d, DEAL_SWAP) + HistoryDealGetDouble(d, DEAL_COMMISSION);
      if(entry == DEAL_ENTRY_IN)
         inDay[k] = DayKey(SrvToUTC((datetime)HistoryDealGetInteger(d, DEAL_TIME))) == dk;
      else if(entry == DEAL_ENTRY_OUT || entry == DEAL_ENTRY_OUT_BY)
         closed[k] = true;
     }
   int n = 0;
   for(int q = 0; q < ArraySize(ids); q++) if(inDay[q] && closed[q] && pnl[q] < 0) n++;
   return n;
  }

double NormalizeLot(double lot)
  {
   double mn = SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_MIN), mx = SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_MAX);
   double st = SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_STEP);
   if(st > 0) lot = MathFloor(lot / st + 1e-9) * st;
   if(lot < mn) return 0;
   return MathMin(lot, mx);
  }

// 1H support/motstand: swing (2 bars paa hver side) fra siste InpZoneDays dager.
// Sone = fra wick til body: motstand [max(open, close), high], support [low, min(open, close)].
bool InH1Zone(const bool bull, const double price, const datetime t)
  {
   MqlRates r[];
   int n = CopyRates(InpSymNas, PERIOD_H1, 1, InpZoneDays * 24 + 8, r);
   if(n < 5) return false;
   for(int i = 2; i < n - 2; i++)
     {
      if(r[i].time + 3 * 3600 > t || r[i].time < t - InpZoneDays * 86400) continue;
      bool isSw = true;
      for(int k = i - 2; k <= i + 2 && isSw; k++)
         if(k != i && (bull ? r[k].low < r[i].low : r[k].high > r[i].high)) isSw = false;
      if(!isSw) continue;
      double lo = bull ? r[i].low : MathMax(r[i].open, r[i].close);
      double hi = bull ? MathMin(r[i].open, r[i].close) : r[i].high;
      if(price >= lo && price <= hi) return true;
     }
   return false;
  }

bool InLondonC(datetime srv)
  {
   if(StringLen(InpLondonC) < 9) return false;
   int a = (int)StringToInteger(StringSubstr(InpLondonC, 0, 2)) * 60 + (int)StringToInteger(StringSubstr(InpLondonC, 2, 2));
   int b = (int)StringToInteger(StringSubstr(InpLondonC, 5, 2)) * 60 + (int)StringToInteger(StringSubstr(InpLondonC, 7, 2));
   int m = NYMinute(SrvToUTC(srv));
   return a <= b ? (m >= a && m < b) : (m >= a || m < b);
  }

// v3.55 (SMT-EMA-4): ATR-forhold paa H1 som i backtesten (backtest/smt_tap/seq4.py):
// H1-barene til og med siste hele time FOER signal-candlen (bar med aapning <= s.t - 1 t),
// TR = max(H-L, |H-forrige C|, |L-forrige C|), ATR = enkelt snitt av siste InpAtrLen TR,
// median av de siste InpAtrMedBars ATR-verdiene (snitt av de to midterste ved partall).
// Returnerer -1 hvis historikken mangler.
double AtrRatio(datetime sigT, double &atrNow, double &atrMed)
  {
   atrNow = 0; atrMed = 0;
   int L = MathMax(InpAtrLen, 1), M = MathMax(InpAtrMedBars, 1);
   int need = L + M;                 // L + M - 1 TR-verdier + 1 forrige close
   MqlRates r[];
   ArraySetAsSeries(r, false);
   int n = CopyRates(InpSymNas, PERIOD_H1, sigT - 3600, need, r);
   if(n < need) return -1;
   if(r[n - 1].time > sigT - 3600) return -1;
   double tr[]; ArrayResize(tr, n);
   tr[0] = 0;
   for(int i = 1; i < n; i++)
      tr[i] = MathMax(r[i].high - r[i].low, MathMax(MathAbs(r[i].high - r[i - 1].close), MathAbs(r[i].low - r[i - 1].close)));
   double atr[]; ArrayResize(atr, M);
   double sum = 0;
   for(int i = 1; i <= L; i++) sum += tr[i];
   // ATR ved bar L (første med L TR-verdier), deretter rullende
   int k = 0;
   for(int j = L; j < n; j++)
     {
      if(j > L) sum += tr[j] - tr[j - L];
      if(j >= n - M) atr[k++] = sum / L;
     }
   if(k != M) return -1;
   atrNow = atr[M - 1];
   ArraySort(atr);
   atrMed = M % 2 == 1 ? atr[M / 2] : 0.5 * (atr[M / 2 - 1] + atr[M / 2]);
   if(atrMed <= 0) return -1;
   return atrNow / atrMed;
  }

bool InOsloWindow(datetime srv, const string w)
  {
   if(StringLen(w) < 9) return false;
   int a = (int)StringToInteger(StringSubstr(w, 0, 2)) * 60 + (int)StringToInteger(StringSubstr(w, 2, 2));
   int b = (int)StringToInteger(StringSubstr(w, 5, 2)) * 60 + (int)StringToInteger(StringSubstr(w, 7, 2));
   datetime utc = SrvToUTC(srv);
   MqlDateTime t; TimeToStruct(utc + (EUDst(utc) ? 2 : 1) * 3600, t);
   int m = t.hour * 60 + t.min;
   return a <= b ? (m >= a && m < b) : (m >= a || m < b);
  }

// Faktor fra ATR (1,0 naar InpATRRisk er av). ratio/full fylles for logg og Render.
double AtrMult(const Sig &s, double &ratio, bool &full)
  {
   ratio = 0; full = false;
   if(!InpATRRisk) return 1.0;
   full = InOsloWindow(s.t + 60, InpAtrFullOslo);
   double an = 0, am = 0;
   ratio = AtrRatio(s.t, an, am);
   if(full) return InpAtrHighMult;
   if(ratio < 0)
     {
      Print("SMT-EMA: mangler H1-historikk til ATR-forholdet, bruker faktor 1,0 denne gangen.");
      return 1.0;
     }
   return ratio > InpAtrThresh ? InpAtrHighMult : InpAtrLowMult;
  }

// v3.51 (SMT-EMA-2.0): C = i 1H-sone eller London-oekta, A = SMT-bias (og ikke C), B = resten
string SetupClass(const Sig &s, bool &bias, bool &zone, bool &lon)
  {
   datetime prev = g_lastSigT[s.bull ? 1 : 0];
   bias = prev > 0 && prev < s.t && s.t - prev <= InpBiasHours * 3600;
   zone = InH1Zone(s.bull, s.level, s.t);
   lon = InLondonC(s.t);
   return zone || lon ? "C" : bias ? "A" : "B";
  }

void Skip(const Sig &s, const string why)
  {
   string m = StringFormat("Signal %s %s ble ikke tatt: %s", s.bull ? "KJOEP" : "SALG",
                           TimeToString(s.t + 60, TIME_DATE | TIME_MINUTES), why);
   Print("SMT-EMA: ", m);
   Notify(m);
  }

void OnSignal(const Sig &s)
  {
   datetime now = TimeTradeServer();
   PrintFormat("SMT-EMA: SIGNAL %s, candle %s, close %.2f, SMT-nivaa %.2f, styrke %.0f %%, sweep %s",
               s.bull ? "KJOEP" : "SALG", TimeToString(s.t, TIME_DATE | TIME_MINUTES), s.price, s.level, s.strength, s.nasSw ? "NAS" : "US500");
   if(now - (s.t + 60) > InpMaxSignalAgeSec) { Skip(s, "signalet er for gammelt (EA-en var forsinket)"); return; }
   if(PositionsForMagic() > 0) { Print("SMT-EMA: hopper over, en SMT-EMA-handel er allerede aapen."); return; }
   long dk = DayKey(SrvToUTC(s.t + 60));
   if(InpMaxLossesDay > 0)
     {
      int losses = LossesForDay(dk);
      if(losses >= InpMaxLossesDay) { Skip(s, IntegerToString(losses) + " tap i dag (maks " + IntegerToString(InpMaxLossesDay) + ")"); return; }
     }
   string g = GuardBlock();
   if(g != "") { Skip(s, g); return; }
   if(InpObeyRender && g_renderBlock != "" && TimeLocal() - g_renderBlockAt < 1800) { Skip(s, "Render: " + g_renderBlock); return; }
   if(InpNewsBias && g_newsOnly != "" && TimeLocal() - g_newsAt < 600)
     {
      if(s.bull && g_newsOnly == "short") { Skip(s, "nyhets-BIAS er SHORT (bare salg)"); return; }
      if(!s.bull && g_newsOnly == "long") { Skip(s, "nyhets-BIAS er LONG (bare kjoep)"); return; }
     }
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED)) { Skip(s, "Algo Trading er slaatt av i MT5"); return; }

   MqlTick tk;
   if(!SymbolInfoTick(InpSymNas, tk) || tk.ask <= 0 || tk.bid <= 0) { Skip(s, "ingen pris paa " + InpSymNas); return; }
   if(InpMaxSpreadPts > 0 && tk.ask - tk.bid > InpMaxSpreadPts)
     { Skip(s, StringFormat("spread %.1f punkter (maks %.1f)", tk.ask - tk.bid, InpMaxSpreadPts)); return; }
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   bool b = s.bull;
   double entry = b ? tk.ask : tk.bid;
   double stopLevel = b ? s.level - InpBufATR * s.atr : s.level + InpBufATR * s.atr;
   double risk = MathMax(b ? entry - stopLevel : stopLevel - entry, MathMax(InpMinSLPts, s.price * InpMinSLPct / 100.0));
   if(InpMaxSLPctSkip > 0 && risk / entry * 100.0 > InpMaxSLPctSkip)
     { Skip(s, StringFormat("SL er %.2f %% unna (maks %.2f %%)", risk / entry * 100.0, InpMaxSLPctSkip)); return; }
   double sl = NormalizeDouble(b ? entry - risk : entry + risk, dg);
   double tp = TPPrice(b, entry, risk, dg);

   double tickSize = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_SIZE);
   double tickValue = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_VALUE_LOSS);
   if(tickValue <= 0) tickValue = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_VALUE);
   if(tickSize <= 0 || tickValue <= 0) { Skip(s, "mangler tickverdi for " + InpSymNas); return; }
   double lossPerLot = risk / tickSize * tickValue;
   bool sBias = false, sZone = false, sLon = false;
   string setup = SetupClass(s, sBias, sZone, sLon);
   double abcMult = !InpABC ? 1.0 : setup == "A" ? InpMultA : setup == "C" ? InpMultC : InpMultB;
   double atrRatio = 0; bool atrFull = false;
   double atrMult = AtrMult(s, atrRatio, atrFull);
   double mult = abcMult * atrMult;
   double riskUsd = AccountInfoDouble(ACCOUNT_BALANCE) * RiskPct() * mult / 100.0;
   PrintFormat("SMT-EMA: oppsett %s (bias %s, 1H-sone %s, London %s), risiko %.2f %%", setup, sBias ? "ja" : "nei", sZone ? "ja" : "nei", sLon ? "ja" : "nei", RiskPct() * mult);
   if(InpATRRisk)
      PrintFormat("SMT-EMA: ATR-forhold %.3f (grense %.2f)%s -> faktor %.2f (A/B/C %.2f)", atrRatio, InpAtrThresh,
                  atrFull ? ", US-aapning (alltid hoey)" : "", atrMult, abcMult);
   double lot = MathMin(riskUsd / lossPerLot, InpMaxLot);
   double marginPerLot = 0;
   if(OrderCalcMargin(b ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, InpSymNas, 1.0, entry, marginPerLot) && marginPerLot > 0)
     {
      double maxByMargin = AccountInfoDouble(ACCOUNT_MARGIN_FREE) * 0.9 / marginPerLot;
      if(lot > maxByMargin) { PrintFormat("SMT-EMA: lot kuttet fra %.2f til %.2f pga. margin", lot, maxByMargin); lot = maxByMargin; }
     }
   lot = NormalizeLot(lot);
   if(lot <= 0) { Skip(s, "lot blir mindre enn minste lot"); return; }

   string comment = "SMT-EMA";
   bool sent = b ? trade.Buy(lot, InpSymNas, 0, sl, tp, comment) : trade.Sell(lot, InpSymNas, 0, sl, tp, comment);
   uint rc = trade.ResultRetcode();
   if(!sent || (rc != TRADE_RETCODE_DONE && rc != TRADE_RETCODE_PLACED && rc != TRADE_RETCODE_DONE_PARTIAL))
     {
      Skip(s, StringFormat("ordren feilet: retcode %d %s", rc, trade.ResultRetcodeDescription()));
      return;
     }
   ulong pos = trade.ResultOrder();
   ulong deal = trade.ResultDeal();
   if(deal > 0 && HistoryDealSelect(deal)) pos = (ulong)HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   double fill = trade.ResultPrice() > 0 ? trade.ResultPrice() : entry;
   // v3.41: ResultPrice kan vaere prisen som ble bedt om, ikke fyllprisen. Bruk posisjonens faktiske aapningspris.
   if(PositionSelectByTicket(pos) && PositionGetDouble(POSITION_PRICE_OPEN) > 0) fill = PositionGetDouble(POSITION_PRICE_OPEN);
   // Hold avstandene fra Pine (risk og RR) maalt fra faktisk fyllpris
   if(MathAbs(fill - entry) >= tickSize && PositionSelectByTicket(pos))
     {
      double sl2 = NormalizeDouble(b ? fill - risk : fill + risk, dg), tp2 = TPPrice(b, fill, risk, dg);
      Known(pos, sl, tp);
      if(EAModify(pos, sl2, tp2)) { sl = sl2; tp = tp2; }
     }
   if(!GlobalVariableCheck("X1R_SL_" + IntegerToString((long)pos))) Known(pos, sl, tp);
   GlobalVariableSet("X1R_RISK_" + IntegerToString((long)pos), risk);
   double realRisk = lot * risk / tickSize * tickValue;
   PrintFormat("SMT-EMA: %s %.2f lot %s @ %.2f SL %.2f TP %.2f risiko %.0f $ (posisjon %I64u)", b ? "KJOEP" : "SALG", lot, InpSymNas, fill, sl, tp, realRisk, pos);
   if(StringLen(InpKey) > 0)
     {
      string url = InpBaseUrl + "/mt5/opened?key=" + UrlEncode(InpKey) + "&strategy=" + UrlEncode(InpStrategyId) +
                   "&symbol=" + UrlEncode(InpSymNas) + "&side=" + (b ? "BUY" : "SELL") + "&position=" + IntegerToString((long)pos) +
                   "&price=" + DoubleToString(fill, dg) + "&sl=" + DoubleToString(sl, dg) + "&tp=" + DoubleToString(tp, dg) +
                   "&lot=" + DoubleToString(lot, 2) + "&risk=" + DoubleToString(realRisk, 2) +
                   "&strength=" + DoubleToString(s.strength, 0) + "&level=" + DoubleToString(s.level, dg) +
                   "&sweeper=" + (s.nasSw ? "NAS100" : "US500") + "&bar_time=" + UrlEncode(TimeToString(s.t, TIME_DATE | TIME_MINUTES)) +
                   "&setup=" + setup + "&bias=" + (sBias ? "1" : "0") + "&zone=" + (sZone ? "1" : "0") + "&lon=" + (sLon ? "1" : "0") +
                   "&risk_pct=" + DoubleToString(RiskPct() * mult, 2) + "&abc=" + (InpABC ? "1" : "0") +
                   "&atr_risk=" + (InpATRRisk ? "1" : "0") + "&atr_ratio=" + DoubleToString(atrRatio, 3) + "&atr_mult=" + DoubleToString(atrMult, 2);
      Enqueue(url);
     }
  }

// Tidsstopp (Pine: maks tid i handel) og trailing SL
void ManageOpen()
  {
   datetime now = TimeTradeServer();
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk == 0 || PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
      if(now - (datetime)PositionGetInteger(POSITION_TIME) >= InpMaxHoldMin * 60)
        {
         if(trade.PositionClose(tk)) Print("SMT-EMA: lukket ", tk, " (maks tid i handel)");
         continue;
        }
      TrailPosition(tk);
     }
  }

// BE og trailing SL som i backtesten: beste pris fra lukkede 1M-barer siden entry.
// BE: ved +g_be flyttes SL til entry. Trail: ved +g_trStart flyttes SL til (beste - g_trDist) R.
// SL flyttes bare i handelens favoer.
void TrailPosition(ulong tk)
  {
   if((g_trStart <= 0 && g_be <= 0) || !PositionSelectByTicket(tk)) return;
   datetime lastClosed = iTime(InpSymNas, PERIOD_M1, 1);
   if(lastClosed <= 0) return;
   string gv = "X1R_RISK_" + IntegerToString((long)PositionGetInteger(POSITION_IDENTIFIER));
   double open = PositionGetDouble(POSITION_PRICE_OPEN), sl = PositionGetDouble(POSITION_SL), tp = PositionGetDouble(POSITION_TP);
   bool b = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   double risk = GlobalVariableCheck(gv) ? GlobalVariableGet(gv) : (tp > 0 && g_rr > 0 ? MathAbs(tp - open) / g_rr : 0);
   if(risk <= 0) return;
   datetime opened = (datetime)PositionGetInteger(POSITION_TIME);
   datetime fromBar = opened - opened % 60;          // baren der handelen ble aapnet
   if(lastClosed < fromBar) return;
   double hi[], lo[];
   int n = CopyHigh(InpSymNas, PERIOD_M1, fromBar, lastClosed, hi);
   if(n <= 0 || CopyLow(InpSymNas, PERIOD_M1, fromBar, lastClosed, lo) != n) return;
   MqlTick t;
   if(!SymbolInfoTick(InpSymNas, t) || t.bid <= 0) return;
   double spread = t.ask - t.bid;
   double best = b ? hi[ArrayMaximum(hi)] : lo[ArrayMinimum(lo)] + spread;   // short: ask-low som i backtesten
   double mfeR = b ? (best - open) / risk : (open - best) / risk;
   double slR = -1e9;                                                        // ny SL i R fra entry
   if(g_be > 0 && mfeR >= g_be) slR = 0.0;
   if(g_trStart > 0 && mfeR >= g_trStart) slR = MathMax(slR, mfeR - g_trDist);
   if(slR <= -1e8) return;
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   double tick = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_SIZE);
   double newSL = NormalizeDouble(b ? open + slR * risk : open - slR * risk, dg);
   if(b ? newSL < sl + tick : (sl > 0 && newSL > sl - tick)) return;          // bare bedre SL
   // Megleren krever minsteavstand fra prisen; er prisen allerede forbi, la eksisterende SL/TP ta det
   double stopsLvl = SymbolInfoInteger(InpSymNas, SYMBOL_TRADE_STOPS_LEVEL) * SymbolInfoDouble(InpSymNas, SYMBOL_POINT);
   if(b ? newSL > t.bid - stopsLvl : newSL < t.ask + stopsLvl) return;
   if(EAModify(tk, newSL, tp))
      PrintFormat("SMT-EMA: %s %I64u: SL flyttet til %.2f (beste %.2fR, SL = %+.2fR)", slR == 0 ? "BE" : "trailing SL", tk, newSL, mfeR, slR);
  }

//+------------------------------------------------------------------+
//| Egen tapsgrense (samme tall som Render-vakten)                   |
//+------------------------------------------------------------------+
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

double g_dayLossPct = 0, g_totLossPct = 0;
datetime g_lastGuard = 0;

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
      if(!trade.PositionClose(tk)) Print("SMT-EMA: klarte ikke lukke ", tk, ": ", trade.ResultRetcodeDescription());
     }
   static datetime lastMsg = 0;
   if(any && TimeLocal() - lastMsg > 60) { lastMsg = TimeLocal(); Print("SMT-EMA: lukker ALLE posisjoner (", why, ")"); Notify("Lukker ALLE posisjoner: " + why); }
  }

void Guard()
  {
   if(InpInitialBalance <= 0) return;
   if(TimeLocal() - g_lastGuard < 1) return;
   g_lastGuard = TimeLocal();
   double eq = AccountInfoDouble(ACCOUNT_EQUITY);
   double dayStart = DayStartBalance();
   g_dayLossPct = MathMax(0.0, (dayStart - eq) / InpInitialBalance * 100.0);
   g_totLossPct = MathMax(0.0, (InpInitialBalance - eq) / InpInitialBalance * 100.0);
   long pragueDay = (long)(PragueDayStartUTC(SrvToUTC(TimeTradeServer())) / 86400);
   if(InpStopDailyPct > 0 && g_dayLossPct >= InpStopDailyPct &&
      !(GlobalVariableCheck(GV_HALTDAY) && (long)GlobalVariableGet(GV_HALTDAY) == pragueDay))
     {
      GlobalVariableSet(GV_HALTDAY, (double)pragueDay);
      string m = StringFormat("Dagsstopp: dagens tap %.2f %% (stopp ved %.1f %%). Ingen nye handler foer i morgen.", g_dayLossPct, InpStopDailyPct);
      Print("SMT-EMA: ", m); Notify(m);
     }
   if(InpStopMaxPct > 0 && g_totLossPct >= InpStopMaxPct && !GlobalVariableCheck(GV_HALTMAX))
     {
      GlobalVariableSet(GV_HALTMAX, 1);
      string m = StringFormat("Kontostopp: totalt tap %.2f %% (stopp ved %.1f %%). Ingen nye handler.", g_totLossPct, InpStopMaxPct);
      Print("SMT-EMA: ", m); Notify(m);
     }
   bool flat = (InpFlattenDailyPct > 0 && g_dayLossPct >= InpFlattenDailyPct) || (InpFlattenMaxPct > 0 && g_totLossPct >= InpFlattenMaxPct);
   if(flat && PositionsTotal() > 0)
      CloseAllAccount(StringFormat("egen tapsgrense: dag %.2f %%, totalt %.2f %%", g_dayLossPct, g_totLossPct));
  }

//+------------------------------------------------------------------+
//| Render: status og handler (koe, tidsavbrudd, aldri blokkerende   |
//| for selve handelen)                                              |
//+------------------------------------------------------------------+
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

int Http(const string method, const string url, string &body)
  {
   char data[], result[];
   string headers = "Content-Type: text/plain\r\n", resHeaders;
   ResetLastError();
   int code = WebRequest(method, url, headers, InpHttpTimeoutMs, data, result, resHeaders);
   if(code == -1)
     {
      int err = GetLastError();
      static datetime lastWarn = 0;
      if(TimeLocal() - lastWarn > 600)
        {
         Print("SMT-EMA: Render svarer ikke (", err, "). Handelen fortsetter. Er URL-en lagt til under Tools > Options > Expert Advisors?");
         lastWarn = TimeLocal();
        }
      return -1;
     }
   body = CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8);
   return code;
  }

void Enqueue(const string url)
  {
   if(StringLen(InpKey) == 0 || g_tester) return;
   int n = ArraySize(g_queue);
   if(n >= 200) Shift(g_queue);
   n = ArraySize(g_queue);
   ArrayResize(g_queue, n + 1);
   g_queue[n] = url;
  }

void Notify(const string text)
  {
   Enqueue(InpBaseUrl + "/mt5/event?key=" + UrlEncode(InpKey) + "&strategy=" + UrlEncode(InpStrategyId) + "&text=" + UrlEncode(text));
  }

string Field(const string text, const string key)
  {
   string parts[];
   int n = StringSplit(text, ';', parts);
   for(int i = 0; i < n; i++)
     {
      int eq = StringFind(parts[i], "=");
      if(eq > 0 && StringSubstr(parts[i], 0, eq) == key) return StringSubstr(parts[i], eq + 1);
     }
   return "";
  }

void NetFail()
  {
   g_netFails++;
   g_nextNet = TimeLocal() + (int)MathMin(60, 5 * MathPow(2, MathMin(g_netFails - 1, 4)));
  }

void NetPump()
  {
   if(StringLen(InpKey) == 0 || g_tester) return;
   if(TimeLocal() < g_nextNet) return;
   // Ingen nettverkskall rundt minuttskiftet, saa en treg Render aldri forsinker en entry.
   int sec = (int)(TimeTradeServer() % 60);
   if(sec < 4 || sec > 55) return;
   string body;
   for(int k = 0; k < 3 && ArraySize(g_queue) > 0; k++)
     {
      int code = Http("POST", g_queue[0], body);
      if(code == -1 || code >= 500) { NetFail(); return; }
      if(code != 200) Print("SMT-EMA: Render avviste melding (", code, "): ", body);
      Shift(g_queue);
      g_netFails = 0;
     }
   if(TimeLocal() - g_lastHb < InpHeartbeatSec) return;
   g_lastHb = TimeLocal();
   string url = InpBaseUrl + "/mt5/heartbeat?key=" + UrlEncode(InpKey) + "&strategy=" + UrlEncode(InpStrategyId) +
                "&account=" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) +
                "&algo=" + ((TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED)) ? "1" : "0") +
                "&vps=" + (TerminalInfoInteger(TERMINAL_VPS) ? "1" : "0") +
                "&balance=" + DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2) +
                "&equity=" + DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2) +
                "&pos=" + IntegerToString(PositionsTotal()) + "&conn=" + (TerminalInfoInteger(TERMINAL_CONNECTED) ? "1" : "0") + "&ver=" + VER + "&mgmt=" + g_mgmt +
                "&abc=" + (InpABC ? "1" : "0") + ":" + DoubleToString(InpMultA, 2) + ":" + DoubleToString(InpMultB, 2) + ":" + DoubleToString(InpMultC, 2) +
                "&atr_risk=" + (InpATRRisk ? "1" : "0") + "&nb=" + (InpNewsBias ? "1" : "0");
   int code = Http("GET", url, body);
   if(code == -1 || code >= 500) { NetFail(); return; }
   g_netFails = 0;
   if(code != 200) { Print("SMT-EMA: Render svarte ", code, ": ", body); return; }
   if(InpNewsBias)
     {
      string o = Field(body, "only");
      if(o != g_newsOnly) Print("SMT-EMA: nyhets-BIAS ", Field(body, "bias"), " -> ", o == "" ? "begge veier" : "bare " + o);
      g_newsOnly = o; g_newsAt = TimeLocal();
     }
   if(!InpObeyRender) return;
   if(Field(body, "cmd") == "close_all") { CloseAllAccount("Render: " + Field(body, "reason")); return; }
   string blk = Field(body, "block");
   if(blk != "")
     {
      if(blk != g_renderBlock) Print("SMT-EMA: Render sier ingen nye handler: ", blk);
      g_renderBlock = blk; g_renderBlockAt = TimeLocal();
     }
   else g_renderBlock = "";
  }

// Meld lukkede X1R-handler (TP/SL/manuelt) til Render.

//+------------------------------------------------------------------+
//| Manuell flytting av SL/TP: EA-en husker hva den selv satte. Er    |
//| SL/TP paa posisjonen noe annet, er det flyttet for haand, og det  |
//| meldes til Render/Telegram (/mt5/modified).                       |
//+------------------------------------------------------------------+
void Known(ulong pos, double sl, double tp)
  {
   GlobalVariableSet("X1R_SL_" + IntegerToString((long)pos), sl);
   GlobalVariableSet("X1R_TP_" + IntegerToString((long)pos), tp);
  }

bool EAModify(ulong pos, double sl, double tp)
  {
   Known(pos, sl, tp);
   return trade.PositionModify(pos, sl, tp);
  }

void ForgetKnown(long pos)
  {
   GlobalVariableDel("X1R_SL_" + IntegerToString(pos));
   GlobalVariableDel("X1R_TP_" + IntegerToString(pos));
  }

void CheckManualMod(ulong pos)
  {
   if(pos == 0 || !PositionSelectByTicket(pos)) return;
   if(PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != InpSymNas) return;
   double sl = PositionGetDouble(POSITION_SL), tp = PositionGetDouble(POSITION_TP);
   string ks = "X1R_SL_" + IntegerToString((long)pos), kt = "X1R_TP_" + IntegerToString((long)pos);
   if(!GlobalVariableCheck(ks) || !GlobalVariableCheck(kt)) { Known(pos, sl, tp); return; }   // ukjent: start her
   double oldSL = GlobalVariableGet(ks), oldTP = GlobalVariableGet(kt);
   double half = SymbolInfoDouble(InpSymNas, SYMBOL_TRADE_TICK_SIZE) / 2.0;
   if(MathAbs(sl - oldSL) <= half && MathAbs(tp - oldTP) <= half) return;   // EA-ens egen endring
   Known(pos, sl, tp);
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   PrintFormat("SMT-EMA: SL/TP flyttet manuelt paa %I64u: SL %.2f -> %.2f, TP %.2f -> %.2f", pos, oldSL, sl, oldTP, tp);
   if(StringLen(InpKey) == 0) return;
   Enqueue(InpBaseUrl + "/mt5/modified?key=" + UrlEncode(InpKey) + "&strategy=" + UrlEncode(InpStrategyId) +
           "&position=" + IntegerToString((long)pos) + "&sl=" + DoubleToString(sl, dg) + "&tp=" + DoubleToString(tp, dg) +
           "&old_sl=" + DoubleToString(oldSL, dg) + "&old_tp=" + DoubleToString(oldTP, dg));
  }

// Posisjonen ble åpnet av denne EA-en (åpnings-dealen har vår magic)
// Magic paa aapnings-dealen til posisjonen (-1 = ukjent). 0 = tatt for haand i MT5.
long OpenMagic(const long posId)
  {
   if(posId <= 0 || !HistorySelectByPosition(posId)) return -1;
   for(int i = 0; i < HistoryDealsTotal(); i++)
     {
      ulong d = HistoryDealGetTicket(i);
      if(HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN) return HistoryDealGetInteger(d, DEAL_MAGIC);
     }
   return -1;
  }
bool OwnPosition(const long posId) { return OpenMagic(posId) == InpMagic; }

// Manuell handel aapnet i MT5: meld den til Render som strategy=manual (TRADE TATT · ✋ Manuelt)
void ReportManualOpen(const ulong deal)
  {
   long posId = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   string sym = HistoryDealGetString(deal, DEAL_SYMBOL);
   int dg = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   bool b = HistoryDealGetInteger(deal, DEAL_TYPE) == DEAL_TYPE_BUY;
   double price = HistoryDealGetDouble(deal, DEAL_PRICE), lot = HistoryDealGetDouble(deal, DEAL_VOLUME);
   double sl = 0, tp = 0;
   if(PositionSelectByTicket((ulong)posId)) { sl = PositionGetDouble(POSITION_SL); tp = PositionGetDouble(POSITION_TP); }
   double ts = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE), tv = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_VALUE);
   double risk = (sl > 0 && ts > 0) ? MathAbs(price - sl) / ts * tv * lot : 0;
   PrintFormat("SMT-EMA: manuell handel %I64d %s %.2f lot %s @ %.2f", posId, b ? "KJOEP" : "SALG", lot, sym, price);
   Enqueue(InpBaseUrl + "/mt5/opened?key=" + UrlEncode(InpKey) + "&strategy=manual&symbol=" + UrlEncode(sym) +
           "&side=" + (b ? "BUY" : "SELL") + "&position=" + IntegerToString(posId) + "&price=" + DoubleToString(price, dg) +
           "&sl=" + DoubleToString(sl, dg) + "&tp=" + DoubleToString(tp, dg) + "&lot=" + DoubleToString(lot, 2) +
           "&risk=" + DoubleToString(risk, 2));
  }

void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
  {
   if(trans.type == TRADE_TRANSACTION_POSITION) { CheckManualMod(trans.position); return; }
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0) return;
   if(!HistoryDealSelect(trans.deal)) return;
   if(HistoryDealGetInteger(trans.deal, DEAL_MAGIC) != InpMagic)
     {
      // Lukket for hånd i MT5 (MC): lukke-dealen har magic 0. Sjekk magic på åpningen av posisjonen.
      // Magic 0 også på åpningen = handel tatt for hånd: meldes som «Manuelt» (InpReportManual).
      long om = OpenMagic(HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID));
      if(om != InpMagic && !(om == 0 && InpReportManual && StringLen(InpKey) > 0)) return;
      if(!HistoryDealSelect(trans.deal)) return;
      if(om == 0 && HistoryDealGetInteger(trans.deal, DEAL_ENTRY) == DEAL_ENTRY_IN) { ReportManualOpen(trans.deal); return; }
     }
   long entry = HistoryDealGetInteger(trans.deal, DEAL_ENTRY);
   if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY) return;
   long posId = HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID);
   ForgetKnown(posId);
   double price = HistoryDealGetDouble(trans.deal, DEAL_PRICE);
   double profit = HistoryDealGetDouble(trans.deal, DEAL_PROFIT) + HistoryDealGetDouble(trans.deal, DEAL_SWAP) +
                   HistoryDealGetDouble(trans.deal, DEAL_COMMISSION);
   long rc = HistoryDealGetInteger(trans.deal, DEAL_REASON);
   string sym = HistoryDealGetString(trans.deal, DEAL_SYMBOL);
   int dg = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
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
   PrintFormat("SMT-EMA: posisjon %I64d lukket (%s) %.2f $", posId, reason, profit);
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
