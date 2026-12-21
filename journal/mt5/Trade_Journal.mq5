//+------------------------------------------------------------------+
//| Trade_Journal.mq5                                                |
//| Sender hver trade på kontoen (EA og manuelle) til journal-       |
//| tjenesten (egen Render-tjeneste, ikke SMT-boten), så Telegram kan be deg journale den med en gang den   |
//| lukkes. Handler ALDRI selv. Trygt å kjøre ved siden av andre EA-er|
//|                                                                  |
//| Oppsett i MT5: Tools > Options > Expert Advisors                 |
//|   - huk av "Allow WebRequest for listed URL"                     |
//|   - legg til adressen til wz-journal-tjenesten på Render         |
//| Dra EA-en på ETT chart per konto (hvilket symbol som helst).     |
//+------------------------------------------------------------------+
#property copyright "WZ Trade Journal"
#property version   "1.00"
#property strict

input string InpBaseUrl       = "";   // Adressen til wz-journal på Render, f.eks. https://wz-journal-xxxx.onrender.com
input string InpKey           = "";   // JOURNAL_KEY fra Render
input int    InpCatchUpHours  = 24;   // Ved oppstart: send trades lukket de siste N timene (0 = av)

ulong  g_deals[];     // deals som venter på å bli sendt
string g_updates[];   // SL/TP-endringer: "posisjon|sl|tp"

//+------------------------------------------------------------------+
string UrlEncode(const string s)
  {
   uchar b[];
   int n = StringToCharArray(s, b, 0, WHOLE_ARRAY, CP_UTF8) - 1;
   string out = "";
   for(int i = 0; i < n; i++)
     {
      uchar c = b[i];
      if((c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
         c == '-' || c == '_' || c == '.' || c == '~')
         out += CharToString(c);
      else
         out += StringFormat("%%%02X", c);
     }
   return(out);
  }

//+------------------------------------------------------------------+
//| Serverens klokke minus UTC, rundet til nærmeste kvarter          |
//+------------------------------------------------------------------+
long ServerOffset()
  {
   long off = (long)(TimeTradeServer() - TimeGMT());
   return((long)MathRound(off / 900.0) * 900);
  }

//+------------------------------------------------------------------+
bool Post(const string body)
  {
   string base = InpBaseUrl;
   while(StringLen(base) > 0 && StringSubstr(base, StringLen(base) - 1) == "/")
      base = StringSubstr(base, 0, StringLen(base) - 1);
   string url = base + "/journal/mt5?key=" + UrlEncode(InpKey);
   char data[], result[];
   StringToCharArray(body, data, 0, WHOLE_ARRAY, CP_UTF8);
   ArrayResize(data, ArraySize(data) - 1);   // uten avsluttende 0
   string headers = "Content-Type: application/x-www-form-urlencoded\r\n", resHeaders;
   ResetLastError();
   int code = WebRequest("POST", url, headers, 10000, data, result, resHeaders);
   if(code == -1)
     {
      static datetime lastWarn = 0;
      if(TimeCurrent() - lastWarn > 300)
        {
         Print("Journal: WebRequest feilet (", GetLastError(),
               "). Er ", InpBaseUrl, " lagt til under Tools > Options > Expert Advisors?");
         lastWarn = TimeCurrent();
        }
      return(false);
     }
   string reply = CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8);
   if(code == 401)
     {
      Print("Journal: feil InpKey (må være JOURNAL_KEY fra Render)");
      return(false);
     }
   if(code != 200)
     {
      Print("Journal: Render svarte ", code, ": ", reply);
      return(false);
     }
   return(true);   // "OK" eller "ERR" (ugyldig deal): ikke prøv igjen
  }

//+------------------------------------------------------------------+
string EntryName(const long e)
  {
   if(e == DEAL_ENTRY_IN)     return("in");
   if(e == DEAL_ENTRY_OUT)    return("out");
   if(e == DEAL_ENTRY_INOUT)  return("inout");
   if(e == DEAL_ENTRY_OUT_BY) return("out_by");
   return("");
  }

//+------------------------------------------------------------------+
//| Bygg body for én deal. "" = ikke en handel (innskudd o.l.)       |
//+------------------------------------------------------------------+
string DealBody(const ulong deal)
  {
   if(!HistoryDealSelect(deal))
      return("");
   long type = HistoryDealGetInteger(deal, DEAL_TYPE);
   if(type != DEAL_TYPE_BUY && type != DEAL_TYPE_SELL)
      return("SKIP");
   string entry = EntryName(HistoryDealGetInteger(deal, DEAL_ENTRY));
   if(entry == "")
      return("SKIP");
   long   pos    = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   string sym    = HistoryDealGetString(deal, DEAL_SYMBOL);
   double profit = HistoryDealGetDouble(deal, DEAL_PROFIT) + HistoryDealGetDouble(deal, DEAL_SWAP)
                   + HistoryDealGetDouble(deal, DEAL_COMMISSION);
   int    dg     = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   long   off    = ServerOffset();
   long   t      = (long)HistoryDealGetInteger(deal, DEAL_TIME) - off;

   string b = "account=" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))
            + "&currency=" + UrlEncode(AccountInfoString(ACCOUNT_CURRENCY))
            + "&deal=" + IntegerToString((long)deal)
            + "&position=" + IntegerToString(pos)
            + "&entry=" + entry
            + "&type=" + (type == DEAL_TYPE_BUY ? "buy" : "sell")
            + "&symbol=" + UrlEncode(sym)
            + "&volume=" + DoubleToString(HistoryDealGetDouble(deal, DEAL_VOLUME), 2)
            + "&price=" + DoubleToString(HistoryDealGetDouble(deal, DEAL_PRICE), dg)
            + "&profit=" + DoubleToString(profit, 2)
            + "&sl=" + DoubleToString(HistoryDealGetDouble(deal, DEAL_SL), dg)
            + "&tp=" + DoubleToString(HistoryDealGetDouble(deal, DEAL_TP), dg)
            + "&magic=" + IntegerToString(HistoryDealGetInteger(deal, DEAL_MAGIC))
            + "&comment=" + UrlEncode(HistoryDealGetString(deal, DEAL_COMMENT))
            + "&time=" + IntegerToString(t);

   if(entry != "in")
     {
      // helt lukket = posisjonen finnes ikke lenger
      bool isOpen = PositionSelectByTicket((ulong)pos);
      b += "&final=" + (isOpen ? "0" : "1");
      // åpningsdata, i tilfelle serveren ikke så inngangen (EA-en var av)
      if(HistorySelectByPosition(pos))
        {
         double vol = 0, px = 0;
         long   side = -1, ot = 0;
         for(int i = 0; i < HistoryDealsTotal(); i++)
           {
            ulong d = HistoryDealGetTicket(i);
            if(HistoryDealGetInteger(d, DEAL_ENTRY) != DEAL_ENTRY_IN)
               continue;
            double v = HistoryDealGetDouble(d, DEAL_VOLUME);
            px  = (px * vol + HistoryDealGetDouble(d, DEAL_PRICE) * v) / MathMax(vol + v, 1e-9);
            vol += v;
            if(side < 0)
              {
               side = HistoryDealGetInteger(d, DEAL_TYPE);
               ot   = (long)HistoryDealGetInteger(d, DEAL_TIME) - off;
              }
           }
         if(side >= 0)
            b += "&pos_side=" + (side == DEAL_TYPE_BUY ? "buy" : "sell")
                 + "&pos_price=" + DoubleToString(px, dg)
                 + "&pos_volume=" + DoubleToString(vol, 2)
                 + "&pos_time=" + IntegerToString(ot);
        }
     }
   return(b);
  }

//+------------------------------------------------------------------+
void QueueDeal(const ulong deal)
  {
   for(int i = 0; i < ArraySize(g_deals); i++)
      if(g_deals[i] == deal)
         return;
   int n = ArraySize(g_deals);
   ArrayResize(g_deals, n + 1);
   g_deals[n] = deal;
  }

//+------------------------------------------------------------------+
void QueueUpdate(const ulong pos)
  {
   if(!PositionSelectByTicket(pos))
      return;
   string sym = PositionGetString(POSITION_SYMBOL);
   int dg = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   string u = IntegerToString((long)pos) + "|" + DoubleToString(PositionGetDouble(POSITION_SL), dg)
              + "|" + DoubleToString(PositionGetDouble(POSITION_TP), dg);
   int n = ArraySize(g_updates);
   ArrayResize(g_updates, n + 1);
   g_updates[n] = u;
  }

//+------------------------------------------------------------------+
void Flush()
  {
   // deals: behold dem som feilet, prøv igjen neste runde
   ulong keep[];
   for(int i = 0; i < ArraySize(g_deals); i++)
     {
      string body = DealBody(g_deals[i]);
      bool ok = (body == "SKIP") || (body != "" && Post(body));
      if(!ok)
        {
         int n = ArraySize(keep);
         ArrayResize(keep, n + 1);
         keep[n] = g_deals[i];
        }
     }
   ArrayFree(g_deals);
   ArrayCopy(g_deals, keep);

   string keepU[];
   for(int i = 0; i < ArraySize(g_updates); i++)
     {
      string p[];
      if(StringSplit(g_updates[i], '|', p) != 3)
         continue;
      string body = "account=" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))
                    + "&position=" + p[0] + "&entry=sl&sl=" + p[1] + "&tp=" + p[2];
      if(!Post(body))
        {
         int n = ArraySize(keepU);
         ArrayResize(keepU, n + 1);
         keepU[n] = g_updates[i];
        }
     }
   ArrayFree(g_updates);
   ArrayCopy(g_updates, keepU);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpKey == "" || InpBaseUrl == "")
     {
      Alert("Trade_Journal: sett InpBaseUrl (wz-journal-adressen) og InpKey (JOURNAL_KEY) fra Render");
      return(INIT_PARAMETERS_INCORRECT);
     }
   if(InpCatchUpHours > 0)
     {
      datetime now = TimeCurrent();
      if(HistorySelect(now - InpCatchUpHours * 3600, now + 86400))
         for(int i = 0; i < HistoryDealsTotal(); i++)
           {
            ulong d = HistoryDealGetTicket(i);
            long e = HistoryDealGetInteger(d, DEAL_ENTRY);
            if(e == DEAL_ENTRY_OUT || e == DEAL_ENTRY_INOUT || e == DEAL_ENTRY_OUT_BY)
               QueueDeal(d);   // serveren hopper over deals den allerede har
           }
     }
   EventSetTimer(3);
   Print("Trade_Journal v1.00 startet på konto ", AccountInfoInteger(ACCOUNT_LOGIN),
         ". ", ArraySize(g_deals), " lukkede deals sendes for sikkerhets skyld.");
   return(INIT_SUCCEEDED);
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   EventKillTimer();
   Flush();
  }

//+------------------------------------------------------------------+
void OnTimer()
  {
   if(ArraySize(g_deals) > 0 || ArraySize(g_updates) > 0)
      Flush();
  }

//+------------------------------------------------------------------+
void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result)
  {
   if(trans.type == TRADE_TRANSACTION_DEAL_ADD && trans.deal > 0)
      QueueDeal(trans.deal);
   else if(trans.type == TRADE_TRANSACTION_POSITION && trans.position > 0)
      QueueUpdate(trans.position);   // SL/TP flyttet
  }
//+------------------------------------------------------------------+
