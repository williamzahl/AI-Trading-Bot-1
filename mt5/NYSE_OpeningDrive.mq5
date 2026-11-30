//+------------------------------------------------------------------+
//| NYSE_OpeningDrive.mq5  (v4)                                      |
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
//| 7. TP = 8R. Ved +2R: legg til 1/2 posisjon, SL på alt til entry. |
//| 8. Alt lukkes 16:00 NY (22:00 Oslo). Maks én handel per dag.     |
//| Risiko: InpRiskPct av balanse; halveres når balansen er mer enn   |
//| InpDDHalvePct under toppen. Ingen nye handler under hard-stopp.   |
//| v4.1: melder status og handler til Render/Telegram (valgfritt,    |
//| InpKey). Handelen avhenger ikke av at Render svarer.              |
//+------------------------------------------------------------------+
#property copyright "NYSE Opening Drive v4"
#property description "NYSE Opening Drive v4.12: NAS100 breakout ved NY open (15:30) med US500-filter, melder til Telegram. Magic 260930."
#property version   "4.12"
#property strict

#include <Trade/Trade.mqh>

input string InpSymNas        = "NAS100";  // NAS-symbol (handles)
input string InpSymSpx        = "US500";   // US500-symbol (filter)
input double InpRiskPct       = 0.6;       // Risiko per handel i % av balanse
input double InpDDHalvePct    = 5.0;       // Halver risiko når balansen er så mange % under toppen (0 = av)
input double InpHardStopPct   = 8.0;       // Ingen nye handler når balansen er så mange % under startbalansen (0 = av)
input double InpStartBalance  = 0.0;       // Startbalanse for hard-stopp (0 = første balanse EA-en ser)
input double InpTP_R          = 8.0;       // Take profit i R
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
string   GV_PEAK, GV_START;

//+------------------------------------------------------------------+
int OnInit()
  {
   if(!SymbolSelect(InpSymNas, true) || !SymbolSelect(InpSymSpx, true))
     { Print("NYSE-OD: finner ikke ", InpSymNas, " eller ", InpSymSpx); return(INIT_PARAMETERS_INCORRECT); }
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpSlippagePts);
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   GV_PEAK  = "NYSE_OD_peak_"  + IntegerToString(login);
   GV_START = "NYSE_OD_start_" + IntegerToString(login);
   double bal = AccountInfoDouble(ACCOUNT_BALANCE);
   if(!GlobalVariableCheck(GV_PEAK)) GlobalVariableSet(GV_PEAK, bal);
   if(!GlobalVariableCheck(GV_START)) GlobalVariableSet(GV_START, InpStartBalance > 0 ? InpStartBalance : bal);
   RecoverPosition();
   EventSetTimer(1);
   Say(StringFormat("NYSE-OD v4.12 startet paa konto %I64d. Risiko %.2f %%, NY = server - %d t.", login, InpRiskPct, InpServerMinusNY));
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason) { EventKillTimer(); SendBye(reason); }
void OnTimer() { Step(); NetPump(); }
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
        { Say("Ingen NYSE-trade i dag: mangler premarket-data"); g_state = 3; return; }
      if(PositionsForMagic() > 0) { g_state = 3; return; }
      g_state = 1;
      Log(StringFormat("Range klar: NAS %.1f-%.1f, US500 %.1f-%.1f. Venter paa sweep.", g_rL, g_rH, g_sL, g_sH));
     }

   int idx = m - openMin;
   MqlRates r;
   if(!BarAt(InpSymNas, bt, r)) return;

   if(g_state == 1)
     {
      if(idx >= InpBreakWindow) { g_state = 3; Say("Ingen NYSE-trade i dag: ingen sweep av range innen vinduet"); return; }
      bool up = r.high > g_rH, dn = r.low < g_rL;
      if(up && dn) { g_state = 3; Say("Ingen NYSE-trade i dag: begge sider av range tatt i samme candle"); return; }
      if(!up && !dn) return;
      g_side = up ? 1 : -1; g_k = idx; g_state = 2;
     }
   if(g_state == 2)
     {
      if(idx > g_k + InpConfirmWait) { g_state = 3; Say("Ingen NYSE-trade i dag: ingen close utenfor range"); return; }
      bool ok = g_side > 0 ? r.close > g_rH : r.close < g_rL;
      if(!ok) return;
      g_state = 3;
      TryEnter(bt, r.close);
     }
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
           { Say("Ingen NYSE-trade i dag: US500 broet range foer NAS"); return; }
        }
   // regel 2: relativ styrke
   MqlRates s;
   if(!BarAt(InpSymSpx, bt, s)) { Say("Ingen NYSE-trade i dag: mangler US500-bar"); return; }
   double rs = d * ((nasClose / g_n0 - 1.0) - (s.close / g_s0 - 1.0)) * 1e4;
   if(rs <= InpMinRS_bp) { Say(StringFormat("Ingen NYSE-trade i dag: NAS ikke sterk nok mot US500 (%.1f bp)", rs)); return; }

   double bal = AccountInfoDouble(ACCOUNT_BALANCE);
   double peak = MathMax(GlobalVariableGet(GV_PEAK), bal); GlobalVariableSet(GV_PEAK, peak);
   double start = GlobalVariableGet(GV_START);
   if(InpHardStopPct > 0 && bal < start * (1.0 - InpHardStopPct / 100.0))
     { Say(StringFormat("Hard-stopp: balansen er over %.1f %% under start. Ingen nye handler.", InpHardStopPct)); return; }
   double riskPct = InpRiskPct;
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
   if(lot <= 0) { Say("Signal hoppet over: lot for liten/ugyldig"); return; }
   double tp = e + d * InpTP_R * risk;
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   sl = NormalizeDouble(sl, dg); tp = NormalizeDouble(tp, dg);
   bool ok = d > 0 ? trade.Buy(lot, InpSymNas, 0, sl, tp, "NYSE-OD") : trade.Sell(lot, InpSymNas, 0, sl, tp, "NYSE-OD");
   if(!ok) { Say(StringFormat("Ordre feilet: %d %s", trade.ResultRetcode(), trade.ResultComment())); return; }
   g_ticket1 = trade.ResultOrder();
   ulong deal = trade.ResultDeal();
   if(deal > 0 && HistoryDealSelect(deal)) g_ticket1 = (ulong)HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   if(PositionSelectByTicket(g_ticket1)) e = PositionGetDouble(POSITION_PRICE_OPEN);
   g_entry = e; g_risk = MathAbs(e - sl); g_tp = tp; g_dir = d; g_lot1 = lot; g_added = false;
   GlobalVariableSet("NYSE_OD_risk_" + IntegerToString((long)g_ticket1), g_risk);
   PrintFormat("NYSE-OD: %s %.2f lot @ %.1f SL %.1f TP %.1f (risiko %.2f %%, RS %.1f bp)", d > 0 ? "LONG" : "SHORT", lot, e, sl, tp, riskPct, rs);
   ReportOpened(g_ticket1, d, e, sl, tp, lot, LotRisk(lot, g_risk), StringFormat("rs_bp=%.1f&risk_pct=%.2f&halved=%d&range_lo=%.1f&range_hi=%.1f", rs, riskPct, riskPct < InpRiskPct ? 1 : 0, g_rL, g_rH));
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

//+------------------------------------------------------------------+
void ManagePosition()
  {
   if(g_ticket1 == 0 || g_added || InpAddAtR <= 0) return;
   if(!PositionSelectByTicket(g_ticket1)) { g_ticket1 = 0; return; }
   MqlTick tk; if(!SymbolInfoTick(InpSymNas, tk)) return;
   double fav = g_dir > 0 ? tk.bid - g_entry : g_entry - tk.ask;
   if(fav < InpAddAtR * g_risk) return;
   int dg = (int)SymbolInfoInteger(InpSymNas, SYMBOL_DIGITS);
   double be = NormalizeDouble(g_entry, dg);
   double step = SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_STEP);
   double addLot = MathFloor(g_lot1 * InpAddSize / step) * step;
   g_added = true;
   trade.PositionModify(g_ticket1, be, g_tp);
   if(addLot >= SymbolInfoDouble(InpSymNas, SYMBOL_VOLUME_MIN))
     {
      bool ok = g_dir > 0 ? trade.Buy(addLot, InpSymNas, 0, be, g_tp, "NYSE-OD add") : trade.Sell(addLot, InpSymNas, 0, be, g_tp, "NYSE-OD add");
      PrintFormat("NYSE-OD: +%.1fR, påfyll %.2f lot %s, SL til entry %.1f", InpAddAtR, addLot, ok ? "OK" : "FEILET", be);
      if(ok)
        {
         ulong pid = trade.ResultOrder(), deal = trade.ResultDeal();
         if(deal > 0 && HistoryDealSelect(deal)) pid = (ulong)HistoryDealGetInteger(deal, DEAL_POSITION_ID);
         double fill = trade.ResultPrice() > 0 ? trade.ResultPrice() : (g_dir > 0 ? tk.ask : tk.bid);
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
   if(any) { Print("NYSE-OD: lukket alt (", why, ")"); g_ticket1 = 0; }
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
   Print("NYSE-OD: gjenopprettet åpen posisjon ", first);
  }
//+------------------------------------------------------------------+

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

void Say(const string text) { Print("NYSE-OD: ", text); Notify(text); }   // logg + Telegram
void Log(const string text) { Print("NYSE-OD: ", text); }                  // bare MT5-loggen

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
         Print("NYSE-OD: Render svarer ikke (", GetLastError(), "). Handelen fortsetter. Er URL-en lagt til under Tools > Options > Expert Advisors?");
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
      if(code != 200) Print("NYSE-OD: Render avviste melding (", code, "): ", body);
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
                "&pos=" + IntegerToString(PositionsTotal()) + "&conn=" + (TerminalInfoInteger(TERMINAL_CONNECTED) ? "1" : "0") + "&ver=4.12";
   int code = HttpCall("GET", url, body);
   if(code == -1 || code >= 500) { NetFail(); return; }
   g_netFails = 0;
   if(code == 200 && StringFind(body, "cmd=close_all") == 0) CloseAll("Render: lukk alt");
  }

// Meld lukkede NYSE-OD-handler (TP/SL/tidsstopp/manuelt) til Render.
void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
  {
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0) return;
   if(!HistoryDealSelect(trans.deal)) return;
   if(HistoryDealGetInteger(trans.deal, DEAL_MAGIC) != InpMagic) return;
   long entry = HistoryDealGetInteger(trans.deal, DEAL_ENTRY);
   if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY) return;
   long posId = HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID);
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
