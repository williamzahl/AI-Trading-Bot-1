// Usage: lab SYMBOL spreadPct crypto(1/0) steps...   -> csv on stdout
#include <bits/stdc++.h>
using namespace std;
struct Bar{double t,o,h,l,c;};
struct Cfg{double step;int n;double slx;double tp;int trend;int dir;}; // tp<=0: grid
int crypto; double spp; double swapL=-0.225,swapS=0.075;
double arr(int y){static map<int,double>m={{2020,.004},{2021,.0005},{2022,.017},{2023,.050},{2024,.051},{2025,.042},{2026,.036}};return m.count(y)?m[y]:.04;}
int yearOf(double t){time_t x=t;tm g;gmtime_r(&x,&g);return g.tm_year+1900;}
struct Sim{
 Cfg c;int s;double real=0,first=0,lot=0,stop=0;bool on=false;double pause=0,roundPL=0;vector<double>e;/*entry per rung, 0=not open*/
 int rounds=0,wins=0,stops=0,orders=0;double sumr=0;
 double lev(int k){return first*(1-s*k*c.step/100);}
 double exitAdj(double b){return s>0?b:b*(1+spp);} double entAdj(double b){return s>0?b*(1+spp):b;}
 double toBidExit(double p){return s>0?p:p/(1+spp);} double toBidEnt(double p){return s>0?p/(1+spp):p;}
 int open(){int n=0;for(double x:e)n+=x>0;return n;}
 double avg(){double a=0;int n=0;for(double x:e)if(x>0)a+=x,n++;return n?a/n:0;}
 void start(double b){first=entAdj(b);double sl=c.step*c.n+c.slx*c.step;double d=0;for(int k=0;k<=c.n;k++)d+=sl-k*c.step;lot=1/(first*d/100);stop=first*(1-s*sl/100);
  e.assign(c.n+1,0);e[0]=first;on=true;roundPL=0;orders++;}
 void book(int k,double px){double g=s*(px-e[k])*lot;roundPL+=g;e[k]=0;}
 void end(double t,bool st){real+=roundPL;rounds++;wins+=roundPL>0;stops+=st;if(roundPL<0)pause=t+86400;roundPL=0;on=false;}
 // move bid from a to b; gap: fills at b
 void move(double t,double a,double b,bool gap,bool ok){
  for(int it=0;it<200;it++){
   if(!on){ if(ok&&t>=pause){start(a);} else return; }
   double best=0;int typ=0,kk=-1;bool fav=s*(b-a)>0;
   if(!fav){ // against: next rung or stop
    double sb=toBidExit(stop);if(s*(b-sb)<=0){best=sb;typ=1;}
    for(int k=1;k<=c.n;k++)if(e[k]==0){double r=toBidEnt(lev(k));if(s*(r-a)<=1e-12*a&&s*(b-r)<=0 || s*(a-r)<=0){double q=s*(a-r)<=0?a:r; if(!typ||s*(q-best)>0){best=q;typ=2;kk=k;}}
      if(c.tp>0||e[k]==0)break;}
   }else{
    if(c.tp>0){double q=toBidExit(avg()*(1+s*c.tp/100));if(s*(b-q)>=0){best=q;typ=3;}}
    else for(int k=0;k<=c.n;k++)if(e[k]>0){double q=toBidExit(lev(k-1));if(s*(b-q)>=0&&(!typ||s*(q-best)<0)){best=q;typ=4;kk=k;}}
   }
   if(!typ)return;
   double f=gap?b:best; if(s*(f-a)*(fav?1:-1)<0)f=a;
   if(typ==1){double px=exitAdj(f)*(1-s*0.0002);for(int k=0;k<=c.n;k++)if(e[k]>0)book(k,px);end(t,true);}
   else if(typ==2){e[kk]=entAdj(f);orders++;}
   else if(typ==3){double px=exitAdj(f);for(int k=0;k<=c.n;k++)if(e[k]>0)book(k,px);end(t,false);}
   else {book(kk,exitAdj(f));if(!open())end(t,false);}
   a=f;
  }}
 double eq(double b){double v=real+roundPL;if(on){double x=exitAdj(b);for(double q:e)if(q>0)v+=s*(x-q)*lot;}return v;}
};
int main(int ac,char**av){
 string sym=av[1];spp=atof(av[2])/100;crypto=atoi(av[3]);string tag=av[4];if(tag.substr(0,6)=="noswap")swapL=swapS=0;
 vector<double>steps;for(int i=5;i<ac;i++)steps.push_back(atof(av[i]));
 FILE*f=fopen(("bin/"+sym+".bin").c_str(),"rb");fseek(f,0,2);size_t n=ftell(f)/40;rewind(f);vector<Bar>v(n);(void)!fread(v.data(),40,n,f);fclose(f);
 // daily EMA200 of closed days
 vector<float>ema(n);{double em=0;long cd=-1;int cnt=0;double lc=0;for(size_t i=0;i<n;i++){long d=v[i].t/86400;if(d!=cd){if(cd>=0){cnt++;em=cnt==1?lc:em+(lc-em)*2/201;}cd=d;}lc=v[i].c;ema[i]=cnt>=200?em:0;}}
 vector<Cfg>cs;for(double st:steps)for(int N:{3,5,10})for(double sx:{1.,3.})for(double tp:{0.,.5,1.,2.})for(int tr:{0,1})for(int d:{1,-1})cs.push_back({st,N,sx,tp*st,tr,d});
 vector<string>out(cs.size());
 #pragma omp parallel for schedule(dynamic)
 for(size_t q=0;q<cs.size();q++){Sim S;S.c=cs[q];S.s=cs[q].dir;double pk=0,dd=0;map<int,double>yr;double last=0;int cy=yearOf(v[200*1440<n?200*1440:0].t);long cd=-1;double pc=0;
  double pkO=-1e9,ddO=0,base24=0;int rO=0;
  // common start: 200 days in, so trend and no-trend cover the same period
  double t0=v[0].t+200*86400.;double inmkt=0,tot=0;
  for(size_t i=0;i<n;i++){auto&b=v[i];if(b.t<t0){pc=b.c;continue;}
   long d=b.t/86400;if(d!=cd){int y=yearOf(b.t);if(y!=cy){yr[cy]=S.eq(pc)-last;last=S.eq(pc);cy=y;if(y==2024){base24=last;pkO=last;rO=S.rounds;}}
     if(cd>=0&&S.on){double a=crypto?0:arr(y);double rt=crypto?(S.s>0?swapL:swapS):(S.s>0?-(a+.025):a-.025);if(tag.substr(0,6)=="noswap")rt=0;S.roundPL+=S.open()*S.lot*pc*rt/360*(d-cd);}cd=d;}
   bool ok=!cs[q].trend||(ema[i]>0&&S.s*(b.o-ema[i])>0);
   if(pc>0)S.move(b.t,pc,b.o,true,false);
   if(b.c>=b.o){S.move(b.t,b.o,b.l,0,ok);S.move(b.t,b.l,b.h,0,ok);S.move(b.t,b.h,b.c,0,ok);}
   else{S.move(b.t,b.o,b.h,0,ok);S.move(b.t,b.h,b.l,0,ok);S.move(b.t,b.l,b.c,0,ok);}
   pc=b.c;double e=S.eq(b.c);pk=max(pk,e);dd=max(dd,pk-e);if(cy>=2024){pkO=max(pkO,e);ddO=max(ddO,pkO-e);}tot++;inmkt+=S.on;}
  double e=S.eq(pc);yr[cy]=e-last;char B[600];double is=0,oos=0;for(auto&p:yr)(p.first<2024?is:oos)+=p.second;
  int L=sprintf(B,"%s,%s,%s,%.2f,%d,%.0f,%.3f,%d,%s,%d,%.1f,%d,%d,%.2f,%.2f,%.2f,%.2f",sym.c_str(),tag.c_str(),cs[q].tp>0?"DCA":"GRID",cs[q].step,cs[q].n,cs[q].slx,cs[q].tp,cs[q].trend,cs[q].dir>0?"L":"S",S.rounds,100.*S.wins/max(1,S.rounds),S.stops,S.orders,is,oos,dd,ddO);
  for(int y=2020;y<=2026;y++)L+=sprintf(B+L,",%.2f",yr.count(y)?yr[y]:0.);
  out[q]=B;}
 for(auto&x:out)puts(x.c_str());
}
