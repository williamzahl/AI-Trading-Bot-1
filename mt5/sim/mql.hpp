// Liten MT5-etterligning: kjører EA-koden (.mq5) som C++ mot 1-minuttsdata. Se README.md.
#include <bits/stdc++.h>
typedef long long datetime; typedef unsigned long ulong; typedef unsigned int uint;
struct string : std::string { using std::string::string; string(){} string(const std::string&s):std::string(s){} };
inline string operator+(const string&a,const string&b){return string((const std::string&)a+(const std::string&)b);}
inline string operator+(const char*a,const string&b){return string(a+(const std::string&)b);}
inline string operator+(const string&a,const char*b){return string((const std::string&)a+b);}
enum ENUM_POSITION_TYPE{POSITION_TYPE_BUY,POSITION_TYPE_SELL}; enum ENUM_ORDER_TYPE{ORDER_TYPE_BUY,ORDER_TYPE_SELL};
enum ENUM_TIMEFRAMES{PERIOD_M1=1,PERIOD_M5=5,PERIOD_M15=15,PERIOD_M30=30,PERIOD_H1=60,PERIOD_H4=240,PERIOD_D1=1440};
enum{SYMBOL_BID,SYMBOL_ASK,SYMBOL_TRADE_TICK_SIZE,SYMBOL_VOLUME_MIN,SYMBOL_VOLUME_MAX,SYMBOL_VOLUME_STEP,SYMBOL_FILLING_MODE,
 POSITION_SYMBOL,POSITION_MAGIC,POSITION_TYPE,POSITION_VOLUME,POSITION_PRICE_OPEN,POSITION_SL,POSITION_TP,POSITION_TIME,POSITION_PROFIT,POSITION_SWAP,
 ACCOUNT_BALANCE,ACCOUNT_EQUITY,ACCOUNT_MARGIN_FREE,ACCOUNT_MARGIN_MODE,ACCOUNT_LOGIN,ACCOUNT_CURRENCY,ACCOUNT_MARGIN_MODE_RETAIL_HEDGING,
 MQL_TRADE_ALLOWED,TERMINAL_TRADE_ALLOWED,MQL_TESTER,DEAL_SYMBOL,DEAL_ENTRY,DEAL_ENTRY_IN,DEAL_ENTRY_OUT,DEAL_MAGIC,DEAL_TYPE,DEAL_TYPE_BUY,DEAL_TYPE_SELL,
 DEAL_POSITION_ID,DEAL_PRICE,DEAL_REASON,DEAL_REASON_SL,DEAL_REASON_TP,DEAL_REASON_SO,DEAL_REASON_EXPERT,DEAL_REASON_CLIENT,DEAL_REASON_MOBILE,DEAL_REASON_WEB,TERMINAL_VPS,TERMINAL_CONNECTED,DEAL_VOLUME,DEAL_PROFIT,DEAL_SWAP,DEAL_COMMISSION,MODE_EMA,PRICE_CLOSE,
 INIT_SUCCEEDED=0,INIT_FAILED=1,INIT_PARAMETERS_INCORRECT=2,INVALID_HANDLE=-1,
 REASON_REMOVE=101,REASON_CHARTCLOSE,REASON_RECOMPILE,REASON_PARAMETERS,REASON_ACCOUNT,SYMBOL_FILLING_FOK=1,SYMBOL_FILLING_IOC=2,ORDER_FILLING_FOK=0,ORDER_FILLING_IOC,ORDER_FILLING_RETURN,
 TRADE_RETCODE_PLACED=10008,TRADE_RETCODE_DONE=10009,TRADE_RETCODE_DONE_PARTIAL=10010};
struct Pos{ulong t;int type;double v,o,sl,tp;datetime tm;double sw;long mg;};
struct Deal{ulong t;datetime tm;int type,entry;double v,p,sw;ulong id;long mg;double px;int why;};
static std::vector<Pos> P; static std::vector<Deal> H; static std::map<std::string,double> GVs;
static double bid_,ask_,bal=50000,lotMin=0.01,lotStep=0.01,marginRate=0.5,pReject=0; static datetime now_; static ulong tk=1; static Pos*sel=nullptr;
static double comm_=0; static bool tester=true,verbose=false; static size_t hFrom=0; static std::mt19937 rng(1); static long nOrders=0,nRej=0;
static string _Symbol="SIM"; static const double _Point=0.01; static const int _Digits=2;
inline double pl(const Pos&p){return p.type==0?(bid_-p.o)*p.v:(p.o-ask_)*p.v;}
inline double SymbolInfoDouble(const string&,int k){return k==SYMBOL_BID?bid_:k==SYMBOL_ASK?ask_:k==SYMBOL_TRADE_TICK_SIZE?0.01:k==SYMBOL_VOLUME_MIN?lotMin:k==SYMBOL_VOLUME_MAX?1e6:lotStep;}
inline long SymbolInfoInteger(const string&,int){return 3;}
inline double equity(){double e=bal;for(auto&p:P)e+=pl(p)+p.sw;return e;}
inline double margin(){double l=0,s=0;for(auto&p:P)(p.type?s:l)+=p.v*bid_*marginRate;return std::max(l,s);}
inline double AccountInfoDouble(int k){return k==ACCOUNT_BALANCE?bal:k==ACCOUNT_EQUITY?equity():equity()-margin();}
inline long AccountInfoInteger(int k){return k==ACCOUNT_MARGIN_MODE?ACCOUNT_MARGIN_MODE_RETAIL_HEDGING:1;}
inline string AccountInfoString(int){return "USD";}
inline long MQLInfoInteger(int k){return k==MQL_TESTER?tester:1;} inline long TerminalInfoInteger(int){return 1;}
inline int PositionsTotal(){return P.size();} inline ulong PositionGetTicket(int i){if(i<0||i>=(int)P.size())return 0;sel=&P[i];return sel->t;}
inline string PositionGetString(int){return _Symbol;} inline long PositionGetInteger(int k){return k==POSITION_MAGIC?sel->mg:k==POSITION_TYPE?sel->type:sel->tm;}
inline double PositionGetDouble(int k){switch(k){case POSITION_VOLUME:return sel->v;case POSITION_PRICE_OPEN:return sel->o;case POSITION_SL:return sel->sl;case POSITION_TP:return sel->tp;case POSITION_PROFIT:return pl(*sel);default:return sel->sw;}}
inline void closePos(size_t i,double px,int why=DEAL_REASON_SL){Pos p=P[i];double g=(p.type==0?px-p.o:p.o-px)*p.v-comm_*p.v*(px+p.o);bal+=g+p.sw;H.push_back({tk++,now_,1-p.type,DEAL_ENTRY_OUT,p.v,g,p.sw,p.t,p.mg,px,why});P.erase(P.begin()+i);}
struct CTrade{long mg=0;uint rc=0;double px=0;
 void SetExpertMagicNumber(ulong m){mg=m;}void SetDeviationInPoints(int){}void SetAsyncMode(bool){}void SetTypeFilling(int){}bool SetTypeFillingBySymbol(const string&){return true;}
 bool rej(){nOrders++;if(pReject>0&&std::uniform_real_distribution<>(0,1)(rng)<pReject){rc=10021;nRej++;return true;}rc=TRADE_RETCODE_DONE;return false;}
 bool op(int ty,double v,double sl,double tp){if(rej())return false;if(v*bid_*marginRate>equity()-margin()){rc=10019;return false;}px=ty?bid_:ask_;P.push_back({tk,ty,v,px,sl,tp,now_,0,mg});H.push_back({tk+1,now_,ty,DEAL_ENTRY_IN,v,0,0,tk,mg,px,DEAL_REASON_EXPERT});tk+=2;return true;}
 bool Buy(double v,const string&,double,double sl,double tp,const string&){return op(0,v,sl,tp);}
 bool Sell(double v,const string&,double,double sl,double tp,const string&){return op(1,v,sl,tp);}
 bool PositionModify(ulong t,double sl,double tp){if(rej())return false;for(auto&p:P)if(p.t==t){p.sl=sl;p.tp=tp;return true;}return false;}
 bool PositionClose(ulong t){if(rej())return false;for(size_t i=0;i<P.size();i++)if(P[i].t==t){closePos(i,P[i].type?ask_:bid_,DEAL_REASON_EXPERT);return true;}return false;}
 uint ResultRetcode(){return rc;}double ResultPrice(){return px;}string ResultRetcodeDescription(){return "sim";}};
inline datetime TimeCurrent(){return now_;} inline ulong GetTickCount64(){return now_*1000ul;}
inline int StringFind(const string&s,const string&x){auto p=s.find(x);return p==std::string::npos?-1:(int)p;} inline string StringSubstr(const string&s,int a,int n=-1){return string(s.substr(a,n<0?std::string::npos:n));}
// Nettkall: skrives til httplog= som «tid metode url». Fila httpcmd= har linjer «fra til svar» (heartbeat-svar, svar FAIL = nettet er nede)
static FILE*httpLog=nullptr; struct Cmd{long a,b;std::string r;}; static std::vector<Cmd> httpCmd;
inline string UrlEncode(const string&s){string o;for(unsigned char c:s){char b[4];if(isalnum(c)||c=='-'||c=='_'||c=='.')o+=c;else{snprintf(b,4,"%%%02X",c);o+=b;}}return o;}
inline int HttpCall(const string&m,const string&u,int,string&body){std::string r="OK";bool hb=u.find("/heartbeat")!=std::string::npos;if(hb)r="NONE";
 for(auto&c:httpCmd)if(now_>=c.a&&now_<c.b){if(c.r=="FAIL"){body="";return -1;}if(hb)r=c.r;}
 if(httpLog)fprintf(httpLog,"%lld %s %s\n",now_,m.c_str(),u.c_str());body=string(r);return 200;} inline int GetLastError(){return 0;}
inline bool GlobalVariableCheck(const string&n){return GVs.count(n);} inline double GlobalVariableGet(const string&n){return GVs[n];}
inline void GlobalVariableSet(const string&n,double v){GVs[n]=v;} inline void GlobalVariableDel(const string&n){GVs.erase(n);}
inline void GlobalVariablesDeleteAll(const string&n){for(auto i=GVs.begin();i!=GVs.end();)i=i->first.rfind(n,0)==0?GVs.erase(i):std::next(i);}
inline bool EventSetTimer(int){return true;} inline void EventKillTimer(){} inline void Comment(const string&){}
template<class...A>void Print(const A&...a){if(!verbose)return;time_t t=now_;char b[32];strftime(b,32,"%F %T ",gmtime(&t));std::cout<<b;((std::cout<<a),...);std::cout<<"\n";}
template<class...A>void Alert(const A&...a){Print("ALERT ",a...);}
inline const char*cs(const string&s){return s.c_str();} template<class T>T cs(T v){return v;}
template<class...A>string StringFormat(const char*f,const A&...a){char b[1000];snprintf(b,1000,f,cs(a)...);return b;}
inline string IntegerToString(long v){return std::to_string(v);} inline string DoubleToString(double v,int d){char b[64];snprintf(b,64,"%.*f",d,v);return b;}
inline string TimeToString(datetime v){return std::to_string(v);}
inline double NormalizeDouble(double v,int d){double m=std::pow(10,d);return std::round(v*m)/m;}
#define MathRound std::round
#define MathFloor std::floor
#define MathPow std::pow
#define MathAbs std::fabs
inline double MathMin(double a,double b){return std::min(a,b);} inline double MathMax(double a,double b){return std::max(a,b);}
inline bool OrderCalcProfit(int ty,const string&,double v,double a,double b,double&r){r=(ty==0?b-a:a-b)*v;return true;}
inline bool OrderCalcMargin(int,const string&,double v,double p,double&r){r=v*p*marginRate;return true;}
template<class T>int ArraySize(const std::vector<T>&v){return v.size();}
template<class T>void ArrayResize(std::vector<T>&v,int n){v.resize(n);}
inline bool HistorySelect(datetime a,datetime){hFrom=H.size();while(hFrom>0&&H[hFrom-1].tm>=a)hFrom--;return true;}
inline int HistoryDealsTotal(){return H.size()-hFrom;} inline ulong HistoryDealGetTicket(int i){return hFrom+i+1;}
inline string HistoryDealGetString(ulong,int){return _Symbol;}
inline long HistoryDealGetInteger(ulong t,int k){Deal&d=H[t-1];return k==DEAL_ENTRY?d.entry:k==DEAL_MAGIC?d.mg:k==DEAL_REASON?d.why:k==DEAL_TYPE?(d.type?DEAL_TYPE_SELL:DEAL_TYPE_BUY):(long)d.id;}
inline double HistoryDealGetDouble(ulong t,int k){Deal&d=H[t-1];return k==DEAL_VOLUME?d.v:k==DEAL_PRICE?d.px:k==DEAL_PROFIT?d.p:k==DEAL_SWAP?d.sw:0;}
// D1-indikatorer på lukkede candles (servertid)
static std::vector<double> dO,dH,dL,dC; static long curDay=-1;
struct Ind{int kind,n;double v=0;size_t done=0;}; static std::vector<Ind> I;
inline int iMA(const string&,int tf,int n,int,int,int){if(tf!=PERIOD_D1)abort();I.push_back({0,n});return I.size()-1;}
inline int iATR(const string&,int tf,int n){if(tf!=PERIOD_D1)abort();I.push_back({1,n});return I.size()-1;}
inline void IndicatorRelease(int){}
inline int BarsCalculated(int){return dC.size()+1;}
inline int CopyBuffer(int h,int,int shift,int,double*o){Ind&x=I[h];if(shift!=1)abort();
 for(;x.done<dC.size();x.done++){size_t i=x.done;if(x.kind==0)x.v=i?x.v+(dC[i]-x.v)*2/(x.n+1):dC[0];
  else if((int)i>=x.n){double s=0;for(size_t j=i-x.n+1;j<=i;j++)s+=std::max(dH[j],dC[j-1])-std::min(dL[j],dC[j-1]);x.v=s/x.n;}}
 o[0]=x.v;return dC.empty()?0:1;}
struct MqlRates{datetime time;double open,high,low,close;}; struct Tf{std::vector<MqlRates> b;MqlRates c{-1};};
static Tf tfs[5]; static const int tfm[5]={1,5,15,30,60};
inline Tf&tfOf(int tf){for(int i=0;i<5;i++)if(tfm[i]==tf)return tfs[i];abort();}
inline void feedTf(datetime t,double o,double h,double l,double c){for(int i=0;i<5;i++){Tf&f=tfs[i];datetime k=t/(tfm[i]*60)*(tfm[i]*60);if(k!=f.c.time){if(f.c.time>=0)f.b.push_back(f.c);f.c={k,o,h,l,c};}else{f.c.high=std::max(f.c.high,h);f.c.low=std::min(f.c.low,l);f.c.close=c;}}}
inline int PeriodSeconds(int tf){return tf*60;}
inline datetime iTime(const string&,int tf,int){return tf==PERIOD_D1?curDay*86400:tfOf(tf).c.time;}
inline int CopyRates(const string&,int tf,int st,int n,std::vector<MqlRates>&r){if(st!=1)abort();auto&b=tfOf(tf).b;if((int)b.size()<n)return -1;r.assign(b.end()-n,b.end());return n;}
inline double iClose(const string&,int,int){return dC.empty()?0:dC.back();}
struct Reg{static std::map<std::string,std::function<void(const char*)>>&m(){static std::map<std::string,std::function<void(const char*)>>x;return x;}
 template<class T>Reg(const char*n,T*p){m()[n]=[p](const char*v){if constexpr(std::is_same_v<T,string>)*p=v;else *p=(T)atof(v);};}};
