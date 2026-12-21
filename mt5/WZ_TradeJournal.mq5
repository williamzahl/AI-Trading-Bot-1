//+------------------------------------------------------------------+
//| WZ_TradeJournal.mq5                                              |
//| Melder HVER posisjon på kontoen (EA-er og manuelle) til Render:  |
//| åpnet og lukket, med konto, symbol, retning, lot, entry, exit,   |
//| SL, TP, P/L (netto), tider og magic number (0 = manuell).        |
//| Render ber deg så journalføre traden i Telegram.                 |
//|                                                                  |
//| Handler ALDRI selv. Én kopi per MT5-terminal, på et hvilket som  |
//| helst chart. Krever: Tools > Options > Expert Advisors >         |
//|   "Allow WebRequest for listed URL" + Render-adressen.           |
//| Oppsett: mt5/TRADE_JOURNAL_OPPSETT.md                            |
//+------------------------------------------------------------------+
#property copyright "WZ"
#property version   "1.00"
#property strict

input string InpBaseUrl       = "https://smt-webhook-4dgq.onrender.com"; // Render-adressen (uten / til slutt)
input string InpKey           = "";   // JOURNAL_KEY fra Render (eller kontoens EA_KEY_...)
input int    InpBackfillHours = 24;   // ved start: meld trades lukket siste X timer (Render hopper over dubletter)

string g_queue[];          // JSON-meldinger som venter på å bli sendt
datetime g_nextTry = 0;    // venter litt etter en nettfeil
int g_fails = 0;

//+------------------------------------------------------------------+
int OnInit()
{
   if(StringLen(InpKey) == 0)
   {
      Alert("WZ Journal: InpKey er tom. Lim inn JOURNAL_KEY fra Render.");
      return INIT_PARAMETERS_INCORRECT;
   }
   Backfill();
   EventSetTimer(2);
   PrintFormat("WZ Journal v1.00 startet på konto %I64d (%s). %d melding(er) i kø.",
               AccountInfoInteger(ACCOUNT_LOGIN), AccountInfoString(ACCOUNT_SERVER), ArraySize(g_queue));
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   if(ArraySize(g_queue) > 0)
      PrintFormat("WZ Journal: %d melding(er) ble ikke sendt. De sendes ved neste start (siste %d timer).",
                  ArraySize(g_queue), InpBackfillHours);
}

void OnTimer()   { Flush(); }
void OnTick()    { }

//+------------------------------------------------------------------+
//| Hver ny deal: åpning eller (siste) lukking av en posisjon         |
//+------------------------------------------------------------------+
void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request,
                        const MqlTradeResult &result)
{
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0)
      return;
   if(!HistoryDealSelect(trans.deal))
      return;
   long dtype = HistoryDealGetInteger(trans.deal, DEAL_TYPE);
   if(dtype != DEAL_TYPE_BUY && dtype != DEAL_TYPE_SELL)
      return;                                   // innskudd, kreditt, gebyr ...
   long entry = HistoryDealGetInteger(trans.deal, DEAL_ENTRY);
   ulong pos  = (ulong)HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID);
   if(entry == DEAL_ENTRY_IN)
      QueueOpen(pos);
   else if(!PositionSelectByTicket(pos))        // delvis lukking: vent til hele posisjonen er lukket
      QueueClose(pos);
   Flush();
}

//+------------------------------------------------------------------+
//| Ved start: åpne posisjoner + posisjoner lukket siste X timer      |
//+------------------------------------------------------------------+
void Backfill()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket > 0)
         QueueOpen((ulong)PositionGetInteger(POSITION_IDENTIFIER));
   }
   if(InpBackfillHours <= 0)
      return;
   datetime to = TimeTradeServer() + 60;
   if(!HistorySelect(to - InpBackfillHours * 3600, to))
      return;
   ulong done[];
   int n = HistoryDealsTotal();
   for(int i = 0; i < n; i++)
   {
      ulong deal = HistoryDealGetTicket(i);
      long entry = HistoryDealGetInteger(deal, DEAL_ENTRY);
      long dtype = HistoryDealGetInteger(deal, DEAL_TYPE);
      if(entry == DEAL_ENTRY_IN || (dtype != DEAL_TYPE_BUY && dtype != DEAL_TYPE_SELL))
         continue;
      ulong pos = (ulong)HistoryDealGetInteger(deal, DEAL_POSITION_ID);
      bool seen = false;
      for(int k = 0; k < ArraySize(done); k++)
         if(done[k] == pos) { seen = true; break; }
      if(seen || PositionSelectByTicket(pos))
         continue;
      int sz = ArraySize(done);
      ArrayResize(done, sz + 1);
      done[sz] = pos;
   }
   for(int k = 0; k < ArraySize(done); k++)
      QueueClose(done[k]);
}

//+------------------------------------------------------------------+
//| Meldinger                                                         |
//+------------------------------------------------------------------+
void QueueOpen(const ulong pos)
{
   if(!PositionSelectByTicket(pos))
      return;
   string sym = PositionGetString(POSITION_SYMBOL);
   int dg = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   string side = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? "BUY" : "SELL";
   string js = Head("open", pos)
      + Str("symbol", sym) + Str("side", side)
      + Num("volume", PositionGetDouble(POSITION_VOLUME), 2)
      + Num("entry", PositionGetDouble(POSITION_PRICE_OPEN), dg)
      + Num("sl", PositionGetDouble(POSITION_SL), dg)
      + Num("tp", PositionGetDouble(POSITION_TP), dg)
      + Int("magic", PositionGetInteger(POSITION_MAGIC))
      + Str("comment", PositionGetString(POSITION_COMMENT))
      + Int("open_time", ToUtc((datetime)PositionGetInteger(POSITION_TIME)), true);
   Push(js);
}

void QueueClose(const ulong pos)
{
   if(!HistorySelectByPosition(pos))
      return;
   string sym = "", side = "", comment = "", reason = "";
   long magic = 0;
   double volIn = 0, pxIn = 0, volOut = 0, pxOut = 0, profit = 0, comm = 0, swap = 0, sl = 0, tp = 0;
   datetime tOpen = 0, tClose = 0;
   int n = HistoryDealsTotal();
   for(int i = 0; i < n; i++)
   {
      ulong d = HistoryDealGetTicket(i);
      long dtype = HistoryDealGetInteger(d, DEAL_TYPE);
      if(dtype != DEAL_TYPE_BUY && dtype != DEAL_TYPE_SELL)
         continue;
      long entry = HistoryDealGetInteger(d, DEAL_ENTRY);
      double v = HistoryDealGetDouble(d, DEAL_VOLUME), px = HistoryDealGetDouble(d, DEAL_PRICE);
      datetime t = (datetime)HistoryDealGetInteger(d, DEAL_TIME);
      comm += HistoryDealGetDouble(d, DEAL_COMMISSION);
      swap += HistoryDealGetDouble(d, DEAL_SWAP);
      profit += HistoryDealGetDouble(d, DEAL_PROFIT);
      if(HistoryDealGetDouble(d, DEAL_SL) > 0) sl = HistoryDealGetDouble(d, DEAL_SL);
      if(HistoryDealGetDouble(d, DEAL_TP) > 0) tp = HistoryDealGetDouble(d, DEAL_TP);
      if(entry == DEAL_ENTRY_IN)
      {
         if(sym == "")
         {
            sym = HistoryDealGetString(d, DEAL_SYMBOL);
            side = dtype == DEAL_TYPE_BUY ? "BUY" : "SELL";
            magic = HistoryDealGetInteger(d, DEAL_MAGIC);
            comment = HistoryDealGetString(d, DEAL_COMMENT);
            tOpen = t;
         }
         volIn += v; pxIn += v * px;
      }
      else
      {
         volOut += v; pxOut += v * px;
         if(t >= tClose)
         {
            tClose = t;
            reason = ReasonText(HistoryDealGetInteger(d, DEAL_REASON));
         }
      }
   }
   if(volOut <= 0 || sym == "")
      return;
   int dg = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   string js = Head("close", pos)
      + Str("symbol", sym) + Str("side", side)
      + Num("volume", volIn, 2)
      + Num("entry", volIn > 0 ? pxIn / volIn : 0, dg)
      + Num("exit", pxOut / volOut, dg)
      + Num("sl", sl, dg) + Num("tp", tp, dg)
      + Num("profit", profit, 2) + Num("commission", comm, 2) + Num("swap", swap, 2)
      + Int("magic", magic) + Str("comment", comment) + Str("reason", reason)
      + Int("open_time", ToUtc(tOpen))
      + Int("close_time", ToUtc(tClose), true);
   Push(js);
}

string ReasonText(const long r)
{
   if(r == DEAL_REASON_SL) return "SL";
   if(r == DEAL_REASON_TP) return "TP";
   if(r == DEAL_REASON_SO) return "SO";
   if(r == DEAL_REASON_EXPERT) return "EA";
   return "MANUAL";
}

//+------------------------------------------------------------------+
//| Sending med kø og nye forsøk                                       |
//+------------------------------------------------------------------+
void Push(const string js)
{
   int n = ArraySize(g_queue);
   for(int i = 0; i < n; i++)
      if(g_queue[i] == js) return;
   ArrayResize(g_queue, n + 1);
   g_queue[n] = js;
}

void Flush()
{
   if(TimeLocal() < g_nextTry)
      return;
   while(ArraySize(g_queue) > 0)
   {
      int code = Post(g_queue[0]);
      if(code == 200 || code == 400)            // 400 = ugyldig melding: ikke prøv igjen
      {
         if(code == 400) Print("WZ Journal: Render avviste meldingen: ", g_queue[0]);
         ArrayRemove(g_queue, 0, 1);
         g_fails = 0;
         continue;
      }
      g_fails++;
      g_nextTry = TimeLocal() + (int)MathMin(300, 5 * g_fails);   // 5 s, 10 s ... maks 5 min
      return;
   }
}

int Post(const string body)
{
   char data[], result[];
   string resHeaders;
   StringToCharArray(body, data, 0, WHOLE_ARRAY, CP_UTF8);
   ArrayResize(data, ArraySize(data) - 1);    // uten avsluttende 0
   string headers = "Content-Type: application/json\r\nX-Journal-Key: " + InpKey + "\r\n";
   ResetLastError();
   int code = WebRequest("POST", InpBaseUrl + "/mt5/journal", headers, 10000, data, result, resHeaders);
   if(code == -1)
   {
      int err = GetLastError();
      if(err == 4014)
         Print("WZ Journal: WebRequest er ikke tillatt. Legg til ", InpBaseUrl,
               " under Tools > Options > Expert Advisors > Allow WebRequest for listed URL.");
      else
         Print("WZ Journal: nettfeil ", err, ", prøver igjen.");
   }
   else if(code == 401)
      Print("WZ Journal: feil nøkkel (InpKey). Bruk JOURNAL_KEY fra Render.");
   else if(code != 200)
      Print("WZ Journal: Render svarte ", code, " (Render starter kanskje opp), prøver igjen.");
   return code;
}

//+------------------------------------------------------------------+
//| JSON og tid                                                       |
//+------------------------------------------------------------------+
long ToUtc(const datetime serverTime)
{
   if(serverTime <= 0) return 0;
   long off = (long)(TimeTradeServer() - TimeGMT());
   off = (long)MathRound(off / 900.0) * 900;    // megler-tidssone, rundet til 15 min
   return (long)serverTime - off;
}

string Esc(string s)
{
   StringReplace(s, "\\", "\\\\");
   StringReplace(s, "\"", "\\\"");
   StringReplace(s, "\n", " ");
   StringReplace(s, "\r", " ");
   return s;
}

string Head(const string event, const ulong pos)
{
   return "{" + Str("event", event)
      + Str("login", IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)))
      + Str("server", AccountInfoString(ACCOUNT_SERVER))
      + Str("position", IntegerToString((long)pos));
}

string Str(const string k, const string v) { return "\"" + k + "\":\"" + Esc(v) + "\","; }
string Num(const string k, const double v, const int dg) { return "\"" + k + "\":" + DoubleToString(v, dg) + ","; }
string Int(const string k, const long v, const bool last = false)
{
   return "\"" + k + "\":" + IntegerToString(v) + (last ? "}" : ",");
}
//+------------------------------------------------------------------+
