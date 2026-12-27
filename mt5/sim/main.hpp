struct Bar{double t,o,h,l,c;};
static double spp=0.00025,swL=-0.225,swS=0.075,slip=0.0002; static long restartEvery=0; static FILE*dump=nullptr; static int dumpMin=15;
void OnTimer();
static void brokerStops(bool gap){for(int i=(int)P.size()-1;i>=0;i--){Pos&p=P[i];double x=p.type?ask_:bid_;int s=p.type?-1:1;
 if(p.sl>0&&s*(x-p.sl)<=0){double f=(gap?x:p.sl)*(1-s*slip);closePos(i,f);}else if(p.tp>0&&s*(x-p.tp)>=0)closePos(i,gap?x:p.tp,DEAL_REASON_TP);}}
static void tick(double b,bool gap){bid_=b;ask_=b*(1+spp);brokerStops(gap);
#ifdef TIMER_EA
 static datetime last=0;if(now_/60==last)return;last=now_/60;OnTimer();
#else
 OnTick();if(!tester){static datetime lt=0;if(now_-lt>=2){lt=now_;OnTimer();}}
#endif
}
static void path(double a,double b){int n=std::max(1,(int)std::ceil(std::fabs(b/a-1)/0.0005));for(int i=1;i<=n;i++)tick(a+(b-a)*i/n,false);}
int main(int ac,char**av){ // main BARFILE [key=value ...]
 std::string f=av[1];double from=0,to=4e9;
 for(int i=2;i<ac;i++){std::string s=av[i];auto e=s.find('=');std::string k=s.substr(0,e);const char*v=av[i]+e+1;double x=atof(v);
  if(k=="spread")spp=x/100;else if(k=="swapL")swL=x/100;else if(k=="swapS")swS=x/100;else if(k=="from")from=x;else if(k=="to")to=x;else if(k=="reject")pReject=x;
  else if(k=="restart")restartEvery=x;else if(k=="comm")comm_=x/100;else if(k=="start")bal=x;else if(k=="dump")dump=fopen(v,"w");else if(k=="dumpmin")dumpMin=x;else if(k=="tester")tester=x;else if(k=="verbose")verbose=x;else if(k=="lotmin")lotMin=lotStep=x;else if(k=="margin")marginRate=x;
  else if(k=="httplog")httpLog=fopen(v,"w");else if(k=="httpcmd"){std::ifstream q(v);Cmd c;while(q>>c.a>>c.b&&std::getline(q>>std::ws,c.r))httpCmd.push_back(c);}
  else if(Reg::m().count(k))Reg::m()[k](v);else{fprintf(stderr,"ukjent %s\n",k.c_str());return 1;}}
 FILE*F=fopen(f.c_str(),"rb");std::vector<Bar>v;Bar b;while(fread(&b,40,1,F)==1)v.push_back(b);fclose(F);
 const double bal0=bal; double pk=bal,dd=0,ddp=0,pc=0,worst=0;bool init=false;std::map<int,double>yr;int maxPos=0;long nb=0,nb0=0;double hi=0,lo=0,op=0,noSL=0;
 for(auto&b:v){long t=(long)b.t+7200;long d=t/86400;
  if(d!=curDay){if(curDay>=0){dO.push_back(op);dH.push_back(hi);dL.push_back(lo);dC.push_back(pc);
     if(init)for(auto&p:P)p.sw+=p.v*pc*(p.type?swS:swL)/360*(d-curDay);}
    curDay=d;op=b.o;hi=b.h;lo=b.l;} hi=std::max(hi,b.h);lo=std::min(lo,b.l);
  feedTf(t,b.o,b.h,b.l,b.c);
  now_=t;if(b.t<from||b.t>to){pc=b.c;continue;}
  bid_=b.o;ask_=b.o*(1+spp);
  if(!init){init=true;int r=OnInit();if(r){printf("INIT %d\n",r);return 1;}}
  tick(b.o,true);now_+=10;
  if(b.c>=b.o){path(b.o,b.l);now_+=20;path(b.l,b.h);now_+=20;path(b.h,b.c);}else{path(b.o,b.h);now_+=20;path(b.h,b.l);now_+=20;path(b.l,b.c);}
  pc=b.c;if(dump&&nb0++%dumpMin==dumpMin-1){double w=0;for(auto&p:P)w+=p.v*(p.type?-b.h*(1+spp):b.l)-(p.type?-1:1)*p.v*p.o+p.sw;fprintf(dump,"%.0f,%.2f,%.2f,%.2f,%zu",b.t,bal,equity(),bal+w,H.size());if(dumpMin!=15){double nt=0;for(auto&p:P)nt+=p.v*p.o;fprintf(dump,",%.0f",nt);}fputc(10,dump);}
  double e=equity();if(e>pk)pk=e;dd=std::max(dd,pk-e);ddp=std::max(ddp,1-e/pk);time_t x=(time_t)b.t;yr[gmtime(&x)->tm_year+1900]=e;maxPos=std::max(maxPos,(int)P.size());
  for(auto&p:P)noSL+=p.sl==0;
  if(restartEvery&&++nb%restartEvery==0){OnDeinit(REASON_PARAMETERS);if(OnInit()){puts("INIT FEIL");return 1;}}
 }
 int w=0,n=0;double big=0;std::map<ulong,int>q;for(auto&d:H)if(d.entry==DEAL_ENTRY_OUT){n++;w+=d.p+d.sw>0;big=std::min(big,d.p+d.sw);}
 printf("slutt %.0f  DD %.1f%%  handler %d  vunnet %.0f%%  maksPos %d  utenSL %.0f  avvist %ld/%ld |",equity(),ddp*100,n,100.*w/std::max(1,n),maxPos,noSL,nRej,nOrders);
 double pr=bal0;for(auto&y:yr){printf(" %d:%+.1f%%",y.first,(y.second/pr-1)*100);pr=y.second;}puts("");
}
