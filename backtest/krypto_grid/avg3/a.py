import numpy as np,numba as nb,sys,itertools
from datetime import datetime,timezone
a=np.fromfile('bin/BTC.bin').reshape(-1,5);a=a[a[:,0]>=1594000000];T,O,H,L,C=a.T
# topp siste 48 t (H1-oppløsning holder)
import pandas as pd
top=pd.Series(H).rolling(2880,min_periods=1).max().shift(1).bfill().values
ema=pd.Series(C[1439::1440]).ewm(span=50,adjust=False).mean().values
SP=.00025;SW=.225/360/1440;MR=.5
@nb.njit(cache=True)
def run(T,O,H,L,C,top,i0,i1,bal0,lot,step,gap,ref,drop,ex,tp,tr,sl,maxn,h1):
    # ref 0=under snitt 1=under siste ordre; ex 0=fast TP, 1=trailing som starter ved snitt+tp; sl % under snitt (0=av), h1: bare ved timeskift
    bal=bal0;n=0;cost=0.;last=0.;lt=0;best=0.;swp=0.;swt=0.;rounds=0;win=0;wo=0.;mxn=0;eqm=bal0;pk=bal0;dd=0.;so=0;won=0;blocked=0;so_t=0.;worst=0.;longest=0;st=0
    yr=np.zeros(8);nmax_t=0.
    for i in range(i0,i1):
        if n:
            swp+=n*lot*C[i]*SW;avg=cost/n;v=n*lot
            # margin/stop-out paa laveste
            fl=(L[i]-avg)*v-swp;eq=bal+fl
            if fl<wo: wo=fl
            if eq<eqm: eqm=eq
            if pk-eq>dd: dd=pk-eq
            m=v*L[i]*MR
            x=0.
            if eq<.5*m or eq<=0: x=L[i];so+=1;so_t=T[i] if so_t==0 else so_t
            elif sl>0 and L[i]<=avg*(1-sl): x=min(O[i],avg*(1-sl))*(1-.0002)
            elif ex==0 and H[i]>=avg*(1+tp): x=max(O[i],avg*(1+tp))
            elif ex==1 and best>0 and L[i]<=max(best*(1-tr),avg*1.0015): x=min(O[i],max(best*(1-tr),avg*1.0015))*(1-.0001)
            if x>0:
                p=(x-avg)*v-swp;bal+=p;swt+=swp;rounds+=1;win+=p>0;worst=min(worst,p);n=0;cost=0.;best=0.;swp=0.;longest=max(longest,i-st)
                pk=max(pk,bal)
                if bal<bal0*.05: break
                continue
            if ex==1 and H[i]>=avg*(1+tp) and H[i]>best: best=H[i]
            e2=bal+(C[i]-avg)*v-swp
            if e2>pk: pk=e2
            r=avg if ref==0 else last
            ok=(i-lt>=gap) and best==0 and n<maxn
            if h1 and int(T[i]//60)%60!=59: ok=False
            if ok and C[i]*(1+SP)<=r*(1-step):
                pr=C[i]*(1+SP)
                if e2-m>=lot*pr*MR: n+=1;cost+=pr;last=pr;lt=i
                else: blocked+=1
                if n>mxn: mxn=n;nmax_t=T[i]
        elif i>i0 and (drop==0 or C[i]<=top[i]*(1-drop)):
            pr=C[i]*(1+SP)
            if bal>=lot*pr*MR: n=1;cost=pr;last=pr;lt=i;best=0.;st=i;mxn=max(mxn,1)
    fl=(C[i1-1]-cost/n)*n*lot-swp if n else 0.
    return bal-bal0,fl,rounds,win,wo,mxn,swt+swp,so,so_t,worst,eqm,blocked,n,longest/1440,nmax_t,dd
D=lambda t:datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m') if t else '-'
def go(nm,frm=1595203200,to=2e9,**k):
    p=dict(bal0=50000.,lot=.01,step=.03,gap=60,ref=0,drop=0.,ex=1,tp=.02,tr=.01,sl=0.,maxn=100000,h1=0);p.update(k)
    i0,i1=np.searchsorted(T,[frm,to]);r=run(T,O,H,L,C,top,i0,i1,*[p[q] for q in 'bal0 lot step gap ref drop ex tp tr sl maxn h1'.split()])
    print(f"{nm:44} lukket {r[0]:+9.0f} åpent {r[1]:+8.0f} ({r[12]} ord) | runder {r[2]} vunnet {100*r[3]/max(1,r[2]):.0f}% | verste åpne {r[4]:8.0f} maks fall {r[15]:.0f} maksordre {r[5]} ({D(r[14])}) swap {r[6]:.0f} | stopout {r[7]} {D(r[8])} verste runde {r[9]:.0f} minEq {r[10]:.0f} lengste {r[13]:.0f}d");return r
if __name__=='__main__':
    print('BTC start/slutt',C[np.searchsorted(T,1595203200)],C[-1],D(T[-1]))
    for ref in(0,1):
        print('== under','snitt' if ref==0 else 'siste ordre')
        for d in(0.,.05):
            for nm,k in(('TP1',dict(ex=0,tp=.01)),('TP3',dict(ex=0,tp=.03)),('trail start1 avst.5',dict(tp=.01,tr=.005)),('trail start2 avst1',dict()),('trail start3 avst2',dict(tp=.03,tr=.02)),('trail start3 avst2 stopp 10%',dict(tp=.03,tr=.02,sl=.10)),('trail start3 avst2 stopp 20%',dict(tp=.03,tr=.02,sl=.2)),('trail start2 avst1 stopp 10%',dict(sl=.1)),('trail start3 avst2 maks 10',dict(tp=.03,tr=.02,maxn=10))):
                go(f"drop{int(d*100)} {nm}",ref=ref,drop=d,**k)
