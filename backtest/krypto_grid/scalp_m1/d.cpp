// M1 DCA-lab, bare trailing. stdin: navn sig N trend step adds hard trail lock maxmin hr vx natt pause
#include <bits/stdc++.h>
using namespace std;struct B{double t,o,h,l,c;};
struct Cfg{string nm;int sig,N,tn;double st;int n;double hd,tr;int lock,mx,hr;double vx;int natt,pause;};
int main(int ac,char**av){double spr=atof(av[1])/1e4,slip=atof(av[2])/1e4;const char*dump=ac>3?av[3]:0;
 vector<B>v;FILE*F=fopen("bin/BTC.bin","rb");B b;while(fread(&b,40,1,F)==1)if(b.t>=1590000000)v.push_back(b);fclose(F);
 int n=v.size();vector<float>atr(n),ad(n),eD(n),eH(n),eM(n);double a=0,d=0,h1=v[0].c,d1=h1,m1=h1;
 for(int i=0;i<n;i++){double p=i?v[i-1].c:v[i].o,tr=(max(v[i].h,p)-min(v[i].l,p))/v[i].c;a+=(tr-a)/60;d+=(tr-d)/1440;atr[i]=a;ad[i]=d;long m=(long)v[i].t/60;
  if(m%60==59)h1+=(v[i].c-h1)*2/51;if(m%15==14)m1+=(v[i].c-m1)*2/51;if(m%1440==1319)d1+=(v[i].c-d1)*2/51;eH[i]=h1;eM[i]=m1;eD[i]=d1;}
 vector<Cfg>C;Cfg c;while(cin>>c.nm>>c.sig>>c.N>>c.tn>>c.st>>c.n>>c.hd>>c.tr>>c.lock>>c.mx>>c.hr>>c.vx>>c.natt>>c.pause)C.push_back(c);
 #pragma omp parallel for schedule(dynamic) ordered
 for(int q=0;q<(int)C.size();q++){Cfg c=C[q];int N=max(1,c.N);vector<int>H(n),L(n);int hb=0,he=0,lb=0,le=0;
  double S[3]={0},G=0,bal=0,gw=0,gl=0,worst=0;long T[3]={0},win=0;double held=0;FILE*D=dump&&C.size()==1?fopen(dump,"w"):0;
  int pos=0,ent=0,k=0,until=0,ls=0;double ep=0,sl=0,best=0,A=0,sz=0,base=0,sw=0,cost=0;const double u=1./(c.n+1);
  auto per=[](double t){return t<1704067200?0:t<1764288000?1:2;};
  auto cl=[&](double x,int i,bool st){x*=1-pos*slip*(st?1:.5);double g=pos*(x*sz-base)/ep+sw;int p=per(v[ent].t);S[p]+=g;G+=g+cost;T[p]++;win+=g>0;(g>0?gw:gl)+=fabs(g);bal+=g;worst=min(worst,g);held+=i-ent;pos=0;
    if(g<0){ls++;if(c.pause&&ls>=3){until=i+c.pause;ls=0;}}else ls=0;};
  for(int i=1500;i<n-1;i++){int j=i-1;
   while(he>hb&&v[H[he-1]].h<=v[j].h)he--;H[he++]=j;while(le>lb&&v[L[le-1]].l>=v[j].l)le--;L[le++]=j;while(H[hb]<i-N)hb++;while(L[lb]<i-N)lb++;
   long mi=(long)v[i].t/60;
   if(pos){double e=pos>0?1:1+spr;
    if(mi%1440==1320)sw+=sz*(pos>0?-0.225:0.075)/360;
    auto P=[&](double x){return pos*x*e;}; double lo=pos>0?P(v[i].l):P(v[i].h),hi=pos>0?P(v[i].h):P(v[i].l),op=P(v[i].o),psl=pos*sl;
    if(op<=psl)cl(v[i].o*e,i,true);
    else{ // paafyll foerst (verst), saa stopp
     while(k<c.n&&lo<=pos*ep-(k+1)*c.st*A*ep){double px=pos*(pos*ep-(k+1)*c.st*A*ep);px*=1+pos*slip*.5;base+=u*px;sz+=u;cost+=u*(spr+1.5*slip);k++;}
     if(lo<=psl)cl(sl,i,true);
     else{double avg=base/sz;if(hi>best)best=hi;double ns=best-c.tr*A*ep;
      if(!c.lock||ns>=pos*avg*(1+pos*(spr+2*slip))){if(ns>pos*sl)sl=pos*ns;}
      if(i-ent>=c.mx||(c.natt&&mi%1440>=1310&&mi%1440<1325))cl(v[i].c*e,i,false);}
    }}
   if(D&&mi%5==4){double e=pos>0?1:1+spr,fl=pos?pos*(v[i].c*e*sz-base)/ep+sw:0,wl=pos?pos*((pos>0?v[i].l:v[i].h*e)*sz-base)/ep+sw:0;fprintf(D,"%.0f,%.6f,%.6f,%.6f\n",v[i].t,bal*100,(bal+fl)*100,(bal+min(wl,fl))*100);}
   if(pos||i<until)continue;int h=mi/60%24,wd=(mi/1440+4)%7;if(c.hr==1&&(h<13||h>=21))continue;if(c.hr==2&&(h<7||h>=21))continue;if(c.natt&&h>=20&&h<23)continue;
   if(c.vx>0&&atr[i]<c.vx*ad[i])continue;double x=v[i].c;
   for(int s=1;s>=-1;s-=2){
    if((c.tn&1)&&s*(x-eD[i])<=0)continue;if((c.tn&2)&&s*(x-eH[i])<=0)continue;if((c.tn&4)&&s*(x-eM[i])<=0)continue;
    if(c.sig==1&&!(s>0?x<v[L[lb]].l:x>v[H[hb]].h))continue; // dipp: ny N-min bunn i long
    if(c.sig==2&&!(s>0?x>v[H[hb]].h:x<v[L[lb]].l))continue; // brudd
    if(c.sig==3){double z=(x/v[i-N].c-1)/(atr[i]*sqrt((double)N));if(s*z>-2.5)continue;} // brå dipp
    pos=s;break;}
   if(!pos)continue;ent=i+1;ep=v[i+1].o*(pos>0?1+spr:1)*(1+pos*slip*.5);A=max((double)atr[i],0.0002);sl=ep*(1-pos*c.hd*A);best=pos*ep;k=0;sz=u;base=u*ep;sw=0;cost=u*(spr+1.5*slip);}
  if(D)fclose(D);long t=T[0]+T[1]+T[2];double dy=(v[n-1].t-v[1500].t)/86400;auto m=[&](int p){return S[p]/max(1L,T[p])*1e4;};
  double yr[3]={(1704067200-v[1500].t)/31557600,(1764288000-1704067200)/31557600.,(v[n-1].t-1764288000)/31557600};
  #pragma omp ordered
  printf("%s,%ld,%.2f,%.1f,%.2f,%.2f,%.2f,%.2f,%.2f,%.1f,%.1f,%.1f,%.0f,%.2f\n",c.nm.c_str(),t,t/dy,100.*win/max(1L,t),gw/max(1e-9,gl),G/max(1L,t)*1e4,m(0),m(1),m(2),S[0]*100/yr[0],S[1]*100/yr[1],S[2]*100/yr[2],held/max(1L,t),worst*100);
 }}
