// rask M1-lab. args: linjer paa stdin: navn sig N k stop trail maxmin hour trend volx pyr  ; kost i miljoe
#include <bits/stdc++.h>
using namespace std;
struct B{double t,o,h,l,c;};vector<B>v;vector<double>atr,aday,emaH,emaD;
struct Cfg{string nm;int sig,N;double k,st,tr;int mx,hr,trn;double vx;int pyr;};
int main(int ac,char**av){
 double spr=atof(av[1])/1e4,slip=atof(av[2])/1e4;const char*dump=ac>3?av[3]:0;double lev=ac>4?atof(av[4]):1.8;
 FILE*F=fopen("bin/BTC.bin","rb");B b;while(fread(&b,40,1,F)==1)if(b.t>=1590000000)v.push_back(b);fclose(F);
 int n=v.size();atr.resize(n);aday.resize(n);emaH.resize(n);emaD.resize(n);
 double a=0,d=0,eh=v[0].c,ed=v[0].c,ph=eh,pd=ed;
 for(int i=0;i<n;i++){double p=i?v[i-1].c:v[i].o,tr=(max(v[i].h,p)-min(v[i].l,p))/v[i].c;a+=(tr-a)/60;d+=(tr-d)/1440;atr[i]=a;aday[i]=d;
  long m=(long)v[i].t/60;if(m%60==59)eh+=(v[i].c-eh)*2/51;if(m%1440==1319)ed+=(v[i].c-ed)*2/51;emaH[i]=eh;emaD[i]=ed;}
 vector<Cfg>C;Cfg c;while(cin>>c.nm>>c.sig>>c.N>>c.k>>c.st>>c.tr>>c.mx>>c.hr>>c.trn>>c.vx>>c.pyr)C.push_back(c);
 #pragma omp parallel for schedule(dynamic) ordered
 for(int q=0;q<(int)C.size();q++){Cfg c=C[q];int N=c.N;
  deque<int>mh,ml;double S[4]={0},G[4]={0};long cnt[4]={0},win=0;double gw=0,gl=0;FILE*D=dump&&C.size()==1?fopen(dump,"w"):0;
  int pos=0,ent=0;double ep=0,sl=0,best=0,R=0,size=0,cost=0;int adds=0;double base=0;int until=0;double bal=0;
  auto per=[&](double t){return t<1704067200?0:t<1764288000?1:2;};
  auto closeP=[&](double x,int i,bool stop){x*=1-pos*slip*(stop?1:.5);double g=0;g=pos*(x*size-base)/1.0; // base=sum(size*price)
    double net=g/ep; // i andel av full posisjon
    double gross=net+cost;int p=per(v[ent].t);S[p]+=net;G[p]+=gross;cnt[p]++;win+=net>0;(net>0?gw:gl)+=fabs(net);bal+=net;pos=0;};
  for(int i=1500;i<n-1;i++){
   // vindu [i-N, i-1]
   int j=i-1;while(!mh.empty()&&v[mh.back()].h<=v[j].h)mh.pop_back();mh.push_back(j);while(!ml.empty()&&v[ml.back()].l>=v[j].l)ml.pop_back();ml.push_back(j);
   while(mh.front()<i-N)mh.pop_front();while(ml.front()<i-N)ml.pop_front();
   if(pos){ // spread: bid=pris, ask=pris*(1+spr): long inn paa ask, short ut paa ask
     double e=pos>0?1:1+spr;double lo=pos>0?v[i].l:-v[i].h*e,hi=pos>0?v[i].h:-v[i].l*e,op=pos*v[i].o*e;
     if(op<=pos*sl)closeP(v[i].o*e,i,true);else if(lo<=pos*sl)closeP(sl,i,true);
     else{ if(c.pyr&&adds<c.pyr&&hi>=pos*ep*(1)+(adds+1)*R*ep){double px=pos*(pos*ep+(adds+1)*R*ep);double ss=1./(c.pyr+1);px*=pos>0?1+spr+slip:1-slip;base+=ss*px;size+=ss;cost+=ss*(spr+slip*2);adds++;}
       if(hi>best)best=hi;double ns=best-c.tr*R*ep;if(ns>pos*sl)sl=pos*ns;
       if(i-ent>=c.mx)closeP(v[i].c*e,i,false);}
   }
   if(D&&(long)v[i].t/60%5==4){double e=pos>0?1:1+spr;double fl=pos?pos*(v[i].c*e*size-base)/ep:0,wl=pos?pos*((pos>0?v[i].l:v[i].h*e)*size-base)/ep:0;fprintf(D,"%.0f,%.5f,%.5f,%.5f,%ld\n",v[i].t,bal*lev*100,(bal+fl)*lev*100,(bal+min(wl,fl))*lev*100,cnt[0]+cnt[1]+cnt[2]);}
   if(pos||i<until)continue;
   int h=((long)v[i].t/3600)%24,wd=(((long)v[i].t/86400)+4)%7;if(c.hr==1&&(h<13||h>=21))continue;if(c.hr==2&&(h<13||h>=16||wd==0||wd==6))continue;
   if(c.vx>0&&atr[i]<c.vx*aday[i])continue;
   double cl=v[i].c;int s=0;
   if(c.sig==0||c.sig==1){if(cl>v[mh.front()].h)s=1;else if(cl<v[ml.front()].l)s=-1;if(s&&c.k>0&&(v[i].h-v[i].l)/cl<c.k*atr[i])s=0;if(c.sig==1)s=-s;}
   else{double r=cl/v[i-N].c-1,z=r/(atr[i]*sqrt((double)N));if(z>c.k)s=1;else if(z<-c.k)s=-1;if(c.sig==3)s=-s;}
   if(!s)continue;
   if(c.trn==1&&s*(cl-emaD[i])<=0)continue;if(c.trn==2&&s*(cl-emaH[i])<=0)continue;if(c.trn==3&&(s*(cl-emaH[i])<=0||s*(cl-emaD[i])<=0))continue;
   // inn paa neste open
   pos=s;ent=i+1;double px=v[i+1].o*(s>0?1+spr:1)*(1+s*slip*.5);ep=px;R=max(c.st*atr[i],0.0004);sl=px*(1-s*R);best=s*px;adds=0;size=c.pyr?1./(c.pyr+1):1;base=size*px;cost=size*(spr+slip*1.5);
   // naar neste bar behandles i loekka brukes hele baren
  }
  if(D)fclose(D);long T=cnt[0]+cnt[1]+cnt[2];double days=(v[n-1].t-v[1500].t)/86400;
  auto m=[&](double*x,int p){return cnt[p]?x[p]/cnt[p]*1e4:0;};
  double GT=(G[0]+G[1]+G[2])/max(1L,T)*1e4,ST=(S[0]+S[1]+S[2])/max(1L,T)*1e4;
  #pragma omp ordered
  printf("%s,%ld,%.2f,%.0f,%.2f,%.2f,%.2f,%.2f,%.2f,%.2f\n",c.nm.c_str(),T,T/days,100.*win/max(1L,T),gl>0?gw/gl:0,GT,ST,m(S,0),m(S,1),m(S,2));
 }}
