// rng SYMBOL spread% -> csv. Range-setup og kort trend, M1-fyll, signal bare på lukkede TF-barer. 1R = tap for hele oppsettet.
#include <bits/stdc++.h>
using namespace std;struct Bar{double t,o,h,l,c;};
double sp;const double SL_SLIP=.0002,SWL=-.225,SWS=.075;
struct TF{int m;vector<double>t,o,h,l,c,atr,adx,bbp,er;vector<int>idx;/*first M1 after close*/};
TF mk(const vector<Bar>&v,int m){TF f;f.m=m;long cur=-1;for(size_t i=0;i<v.size();i++){long k=(long)v[i].t/(m*60);if(k!=cur){if(cur>=0)f.idx.push_back(i);cur=k;f.t.push_back(k*m*60.);f.o.push_back(v[i].o);f.h.push_back(v[i].h);f.l.push_back(v[i].l);f.c.push_back(v[i].c);}else{f.h.back()=max(f.h.back(),v[i].h);f.l.back()=min(f.l.back(),v[i].l);f.c.back()=v[i].c;}}
 int n=f.idx.size();f.atr.assign(n,0);f.adx.assign(n,99);f.bbp.assign(n,1);f.er.assign(n,1);double a=0,p=0,q=0,x=0;vector<double>w(n,0);
 for(int i=1;i<n;i++){double tr=max(f.h[i],f.c[i-1])-min(f.l[i],f.c[i-1]),u=f.h[i]-f.h[i-1],d=f.l[i-1]-f.l[i];double P=u>d&&u>0?u:0,D=d>u&&d>0?d:0;double k=1/14.;a+=k*(tr-a);p+=k*(P-p);q+=k*(D-q);double dx=p+q>0?100*fabs(p-q)/(p+q):0;x+=k*(dx-x);f.atr[i]=a;if(i>60)f.adx[i]=x;
  if(i>=20){double s=0,z=0;for(int j=i-19;j<=i;j++)s+=f.c[j];s/=20;for(int j=i-19;j<=i;j++)z+=(f.c[j]-s)*(f.c[j]-s);w[i]=sqrt(z/20)/s;}
  if(i>=520){int c=0;for(int j=i-500;j<i;j++)c+=w[j]<w[i];f.bbp[i]=c/500.;}}
 return f;}
struct St{double tot=0,pk=0,dd=0,is=0,oos=0,ss=0,sso=0;int n=0,no=0,w=0;map<int,double>y;vector<pair<double,double>>tr;
 void add(double t,double r){time_t x=t;int yy=gmtime(&x)->tm_year+1900;y[yy]+=r;n++;w+=r>0;tot+=r;pk=max(pk,tot);dd=max(dd,pk-tot);ss+=r*r;if(yy>=2024){oos+=r;no++;sso+=r*r;}else is+=r;}};
struct Pos{int s;double e,tp,lot,t;};
int main(int ac,char**av){int FR=ac>3?atoi(av[3]):0,BR=ac>4?atoi(av[4]):0;string sym=av[1];sp=atof(av[2])/100;FILE*F=fopen(("bin/"+sym+".bin").c_str(),"rb");vector<Bar>v;Bar b;while(fread(&b,40,1,F)==1)v.push_back(b);fclose(F);
 vector<TF>tf;for(int m:{15,60,240})tf.push_back(mk(v,m));
 double t0=v[0].t+200*86400.;
 vector<vector<double>>rsi(3),dtr(3),e200(3);{vector<double>dc;vector<double>dt;TF D=mk(v,1440);double e=D.c[0];map<long,int>sg;for(size_t i=0;i<D.idx.size();i++){e+=(D.c[i]-e)*2/51;sg[(long)(D.t[i]/86400)+1]=D.c[i]>e?1:-1;}
  for(int k=0;k<3;k++){auto&f=tf[k];int n=f.idx.size();double g=0,l=0,em=f.c[0];for(int i=0;i<n;i++){double d=i?f.c[i]-f.c[i-1]:0;g+=(max(d,0.)-g)/14;l+=(max(-d,0.)-l)/14;rsi[k].push_back(100*g/max(g+l,1e-12));em+=(f.c[i]-em)*2/201;e200[k].push_back(f.c[i]>em?1:-1);dtr[k].push_back(sg.count((long)((f.t[i]+f.m*60)/86400))?sg[(long)((f.t[i]+f.m*60)/86400)]:0);}}}
 struct J{int k,N,det,strat;double buf;};vector<J>js;
 for(int k=0;k<3;k++)for(int N:{24,48,96})for(int d=0;d<5;d++)for(int s:(FR?vector<int>{0,1}:vector<int>{3,4}))for(double bf:{.25,.5})js.push_back({k,N,d,s,bf});
 
 vector<string>out(js.size());const char*dn[]={"ingen","ADX<20","BBsmal","ER<.2","boks"};const char*sn[]={"fade->midt","fade->kant","grid","brudd 2R","brudd trail"};
 #pragma omp parallel for schedule(dynamic)
 for(size_t q=0;q<js.size();q++){J j=js[q];const TF&f=tf[j.k];St S;int n=f.idx.size();
  auto cost=[&](const Pos&p,double x,double t){return p.lot*(p.s*(x-p.e)-p.e*sp+p.e*(p.s>0?SWL:SWS)*(t-p.t)/31104000.);};
  if(j.strat>=10){ // trend: 10 EMA, 11 Donchian (ut på halv lengde)
   double em=f.c[0];Pos p{0};double sl=0;int used=0;
   for(int i=1;i<n;i++){em+=(f.c[i]-em)*2/(j.N+1);if(i<max(300,j.N)||f.t[i]<t0)continue;int sg=p.s;
    if(j.strat==10)sg=f.c[i]>em?1:-1;else{double H=-1,L=1e18,h=-1,l=1e18;for(int z=i-j.N;z<i;z++){H=max(H,f.h[z]);L=min(L,f.l[z]);if(z>=i-j.N/2){h=max(h,f.h[z]);l=min(l,f.l[z]);}}
      if(p.s>0&&f.c[i]<l)sg=0;if(p.s<0&&f.c[i]>h)sg=0;if(f.c[i]>H)sg=1;if(f.c[i]<L)sg=-1;}
    double x=v[f.idx[i]].o,tt=v[f.idx[i]].t;
    if(p.s&&sg!=p.s){S.add(tt,cost(p,x,tt));p.s=0;}
    if(sg!=used&&j.strat==10)used=0;
    if(!p.s&&sg&&(j.strat==11||used!=sg)){double d=j.buf*f.atr[i];p={sg,x,0,1/d,tt};sl=x-sg*d;used=sg;}
    if(p.s){size_t e=i+1<n?f.idx[i+1]:v.size();for(size_t m=f.idx[i];m<e;m++){double w=p.s>0?v[m].l:v[m].h;if(p.s*(w-sl)<=0){double fx=p.s*(v[m].o-sl)<0?v[m].o:sl;S.add(v[m].t,cost(p,fx*(1-p.s*SL_SLIP),v[m].t));p.s=0;break;}}}
   }
  }else{
   bool on=false;double hi=0,lo=0,H=0;int dead=0;vector<Pos>P;double acc=0;bool any=false,armed[8]={};double lot=0,best=0,tsl=0;bool used=false;
   for(int i=max(520,j.N);i<n;i++){ if(f.t[i]<t0)continue;
    size_t m0=f.idx[i],m1=i+1<n?f.idx[i+1]:v.size();
    bool brk=j.strat>=3;
    if(on&&i>=dead&&!(brk&&P.size())){double x=v[m0].o,tt=v[m0].t;for(auto&p:P)acc+=cost(p,x,tt);P.clear();if(any)S.add(tt,acc);on=false;}
    if(brk&&P.size()&&i>=dead+2*j.N){acc+=cost(P[0],v[m0].o,v[m0].t);S.add(v[m0].t,acc);P.clear();on=false;}
    if(!on){double h=-1,l=1e18;for(int z=i-j.N+1;z<=i;z++){h=max(h,f.h[z]);l=min(l,f.l[z]);}
      double er=fabs(f.c[i]-f.c[i-j.N]);{double s=0;for(int z=i-j.N+1;z<=i;z++)s+=fabs(f.c[z]-f.c[z-1]);er/=s;}
      bool ok=j.det==0||(j.det==1&&f.adx[i]<20)||(j.det==2&&f.bbp[i]<.3)||(j.det==3&&er<.2/ sqrt(j.N/24.))||(j.det==4&&h-l<f.atr[i]*sqrt(j.N)*.9);
      double c=f.c[i];if(ok&&(h-l)/c>.004&&c>l&&c<h){on=true;hi=h;lo=l;H=h-l;dead=i+j.N;any=false;acc=0;used=false;for(bool&z:armed)z=true;
        if(j.strat<2)lot=1/((.1+j.buf)*H);else if(j.strat==2)lot=1/(H*(3*j.buf+0+1/6.+1/3.));else lot=1/((.05+j.buf*2)*H);}}
    if(!on)continue;
    if(FR&&i>dead-j.N&&P.empty()){double x=v[m0].o,up=hi+j.buf*H,dn=lo-j.buf*H,mid=(hi+lo)/2,rg=max(f.h[i]-f.l[i],1e-9);
     if(any){S.add(v[m0].t,acc);acc=0;any=false;}
     for(int s:{1,-1}){bool ok=s>0?(f.l[i]<lo&&f.c[i]>lo):(f.h[i]>hi&&f.c[i]<hi);
      double wick=s>0?(min(f.o[i],f.c[i])-f.l[i])/rg:(f.h[i]-max(f.o[i],f.c[i]))/rg;double R=rsi[j.k][i];
      if(FR==2)ok=ok&&(s>0?R<35:R>65);if(FR==3)ok=ok&&wick>=.5;if(FR==4)ok=ok&&dtr[j.k][i]==s;
      double tp=j.strat?(s>0?hi-.1*H:lo+.1*H):mid,sl=s>0?dn:up;
      if(ok&&s*(tp-x)>0&&s*(x-sl)>.02*H){P.push_back({s,x,tp,1/(s*(x-sl)),v[m0].t});any=true;break;}}}
    if(brk&&BR&&P.empty()&&i>dead-j.N){int s=f.c[i]>hi?1:f.c[i]<lo?-1:0;
     if(s){time_t q=(time_t)v[m0].t;tm g;gmtime_r(&q,&g);bool ok=true;double body=fabs(f.c[i]-f.o[i])/max(f.h[i]-f.l[i],1e-9);
      if(BR==2)ok=dtr[j.k][i]==s;if(BR==3)ok=e200[j.k][i]==s;if(BR==4)ok=g.tm_wday>0&&g.tm_wday<6;if(BR==5)ok=g.tm_hour>=12&&g.tm_hour<21;if(BR==6)ok=body>=.6;if(BR==7)ok=s*(rsi[j.k][i]-50)>10;
      if(ok){double x=v[m0].o,r=(.05+j.buf*2)*H;P.push_back({s,x,j.strat==3?x+s*2*r:0,lot,v[m0].t});tsl=x-s*r;best=x;used=true;}else{on=false;continue;}}
     else if(v[m0].o>hi+j.buf*H||v[m0].o<lo-j.buf*H){on=false;continue;}}
    for(size_t m=m0;m<m1&&on;m++){const Bar&B=v[m];double pt[4]={B.o,B.c>=B.o?B.l:B.h,B.c>=B.o?B.h:B.l,B.c};double a=m?v[m-1].c:B.o;
     for(int z=0;z<4&&on;z++){double e=pt[z];bool gap=z==0;double t=B.t;
      if(!brk){ double up=hi+j.buf*H,dn=lo-j.buf*H,mid=(hi+lo)/2;
       auto lvl=[&](double L){return gap?e:L;};
       // rekkefolge langs a->e: TP foerst, saa nye ordre, saa stopp
       for(size_t k=0;k<P.size();){Pos&p=P[k];if(p.s*(e-p.tp)>=0){acc+=cost(p,lvl(p.tp),t);P.erase(P.begin()+k);}else k++;}
       if(j.strat<2){if(!FR&&P.empty()&&any){S.add(t,acc);acc=0;any=false;}
        if(!FR&&P.empty()){double L=lo+.1*H,U=hi-.1*H;double off=.1*H;if(e<=L&&e<a){double x=a<=L?a:lvl(L);if(x>dn)P.push_back({1,x,j.strat?U:mid,lot,t}),any=true;}else if(e>=U&&e>a){double x=a>=U?a:lvl(U);if(x<up)P.push_back({-1,x,j.strat?L:mid,lot,t}),any=true;}}}
       else for(int g=0;g<3;g++)for(int s:{1,-1}){double L=s>0?lo+g*H/6:hi-g*H/6;bool have=false;for(auto&p:P)have|=p.s==s&&fabs(p.tp-(L+s*H/6))<1e-9*H+1e-9;if(!have&&s*(e-L)<=0&&s*(e-a)<0){double x=s*(a-L)<=0?a:lvl(L);if(s*(x-(s>0?dn:up))>0&&s*(x-(L+s*H/6))<0)P.push_back({s,x,L+s*H/6,lot,t}),any=true;}}
       if(e<=dn||e>=up){double x=gap?e:(e<=dn?dn:up);for(auto&p:P)acc+=cost(p,x*(1-p.s*SL_SLIP),t);P.clear();if(any)S.add(t,acc);on=false;}
      }else{
       if(!BR&&P.empty()&&!used){double U=hi+.05*H,L=lo-.05*H;int s=e>=U?1:e<=L?-1:0;if(s){double x=gap?e:(s>0?U:L);x*=1+s*SL_SLIP;double r=(.05+j.buf*2)*H;P.push_back({s,x,j.strat==3?x+s*2*r:0,lot,t});tsl=x-s*r;best=x;used=true;}}
       else if(P.size()){Pos&p=P[0];double r=(.05+j.buf*2)*H;if(p.s*(e-tsl)<=0){double x=gap?e:tsl;S.add(t,cost(p,x*(1-p.s*SL_SLIP),t));P.clear();on=false;}
        else if(j.strat==3&&p.s*(e-p.tp)>=0){S.add(t,cost(p,gap?e:p.tp,t));P.clear();on=false;}
        else if(j.strat==4&&p.s*(e-best)>0){best=e;if(p.s*(best-p.s*2*r-tsl)>0)tsl=best-p.s*2*r;}}}
      a=e;}}
   }}
  char B[700];int m=f.m;double ni=S.n-S.no;double mo=S.no?S.oos/S.no:0,mi=ni?S.is/ni:0;double to=S.no>2?S.oos/sqrt(S.sso):0,ti=ni>2?S.is/sqrt(S.ss-S.sso):0;
  int L=sprintf(B,"%s,%d,%d,%s,%s,%.2f,%d,%.1f,%.1f,%.1f,%.1f,%.3f,%.3f,%.2f,%.2f",sym.c_str(),m,j.N,j.strat>=10?"-":dn[j.det],j.strat==10?"trend EMA":j.strat==11?"trend Donchian":sn[j.strat],j.buf,S.n,100.*S.w/max(1,S.n),S.is,S.oos,S.dd,mi,mo,ti,to);
  for(int y=2020;y<=2026;y++)L+=sprintf(B+L,",%.1f",S.y[y]);out[q]=B;}
 for(auto&x:out)puts(x.c_str());}
