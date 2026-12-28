# Oppskriften fra bildet: long og short samtidig, alt skjer bare ved sjekk (hver N time):
# lukk siden hvis snittet er > tp i pluss, ellers 0,01 lot til hvis prisen er 3 % feil vei. Ingen trailing.
import numpy as np,numba as nb
from datetime import datetime,timezone
a=np.fromfile('bin/BTC.bin').reshape(-1,5);a=a[a[:,0]>=1594000000];T,O,H,L,C=a.T
import pandas as pd
_d=pd.Series(C,index=(T//86400).astype(int)).groupby(level=0).last();_t=np.sign(_d-_d.ewm(span=50,adjust=False).mean()).shift(1).fillna(0)
TR=_t.reindex((T//86400).astype(int)).values.astype(float)  # trend fra gaarsdagens D1 mot EMA50
SP=.00025
@nb.njit(cache=True)
def run(T,H,L,C,i0,i1,bal0,lot,step,N,ref,tp,sl,maxn,sides,hedge,bar,tf,ph,TR):
    bal=bal0;n=np.zeros(2);cost=np.zeros(2);last=np.zeros(2);sw=np.zeros(2);mx=np.zeros(2);pnl=np.zeros(2);R=np.zeros(2);W=np.zeros(2)
    wo=0.;mineq=bal0;pk=bal0;dd=0.;so=0;so_t=0.;swt=0.
    rate=(.225/360/1440*bar,-.075/360/1440*bar)
    def_s=(1.,-1.)
    for i in range(i0,i1):
        # verste punkt i minuttet, begge sider paa samme pris
        eqw=1e18;vL=n[0]*lot;vS=n[1]*lot
        if vL+vS>0:
            for s in range(2):
                x=n[s]*lot*C[i]*rate[s];sw[s]+=x;swt+=x
            for p in (L[i],H[i]*(1+SP)):
                fl=p*(vL-vS)-lot*(cost[0]-cost[1])-sw[0]-sw[1]
                if bal+fl<eqw: eqw=bal+fl;wp=p;wf=fl
            wo=min(wo,wf);mineq=min(mineq,eqw);dd=max(dd,pk-eqw)
            m=(max(vL,vS) if hedge else vL+vS)*wp*.5
            if eqw<.5*m or eqw<=0:
                so+=1;so_t=T[i] if so_t==0 else so_t
                for s in range(2):
                    if n[s]>0: pp=(wp*n[s]-cost[s])*lot*def_s[s]-sw[s];bal+=pp;pnl[s]+=pp;R[s]+=1;n[s]=0;cost[s]=0;sw[s]=0
                if bal<bal0*.05: break
                continue
            if sl>0:
                for s in range(2):
                    if n[s]>0:
                        av=cost[s]/n[s];lv=av*(1-sl*def_s[s])
                        if (s==0 and L[i]<=lv) or (s==1 and H[i]*(1+SP)>=lv):
                            if s==0: x=min(C[i-1],lv)*.9998
                            else: x=max(C[i-1],lv)*1.0002
                            pp=(x-av)*n[s]*lot*def_s[s]-sw[s];bal+=pp;pnl[s]+=pp;R[s]+=1;n[s]=0;cost[s]=0;sw[s]=0
        if (int(T[i]//60)+int(bar)+int(ph))%(60*N)!=0: continue
        b=C[i];k=C[i]*(1+SP)
        for s in range(2):
            if not (sides>>s)&1: continue
            op=k if s==0 else b;cl=b if s==0 else k
            if n[s]>0:
                av=cost[s]/n[s];g=(cl/av-1)*def_s[s]
                if g>tp:
                    pp=(cl-av)*n[s]*lot*def_s[s]-sw[s];bal+=pp;pnl[s]+=pp;R[s]+=1;W[s]+=pp>0;n[s]=0;cost[s]=0;sw[s]=0
            r=0. if n[s]==0 else (cost[s]/n[s] if ref==0 else last[s])
            if n[s]==0 and tf>0 and TR[i]*def_s[s]*(1 if tf==1 else -1)<=0: continue
            if n[s]==0 or ((op/r-1)*def_s[s]<=-step and n[s]<maxn):
                vL=n[0]*lot;vS=n[1]*lot;eq=bal+b*vL-k*vS-lot*(cost[0]-cost[1])-sw[0]-sw[1]
                nL=vL+(lot if s==0 else 0);nS=vS+(lot if s==1 else 0)
                if eq>=(max(nL,nS) if hedge else nL+nS)*k*.5: n[s]+=1;cost[s]+=op;last[s]=op;mx[s]=max(mx[s],n[s])
        e=bal+b*n[0]*lot-k*n[1]*lot-lot*(cost[0]-cost[1])-sw[0]-sw[1]
        if e>pk: pk=e
    b=C[i1-1];fl=b*n[0]*lot-b*(1+SP)*n[1]*lot-lot*(cost[0]-cost[1])-sw[0]-sw[1]
    return bal-bal0,fl,pnl,R,W,wo,mx,swt,so,so_t,mineq,dd,n
D=lambda t:datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m') if t else '-'
S=lambda s:datetime.strptime(s,'%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp()
def R1(f,t,**k):
    p=dict(bal0=50000.,lot=.01,step=.03,N=1,ref=0,tp=.01,sl=0.,maxn=1e9,sides=3,hedge=1,bar=1.,tf=0,ph=0);p.update(k)
    i0,i1=np.searchsorted(T,[f,t]);return run(T,H,L,C,i0,i1,*p.values(),TR)
def go(nm,f=1595203200,t=2e9,**k):
    r=R1(f,t,**k);print(f"{nm:34} lukket {r[0]:+8.0f} åpent {r[1]:+8.0f} sum {r[0]+r[1]:+8.0f} | long {r[2][0]:+.0f} short {r[2][1]:+.0f} | runder {int(r[3].sum())} vunnet {100*r[4].sum()/max(1,r[3].sum()):.0f}% | verste åpne {r[5]:.0f} maks fall {r[11]:.0f} minEq {r[10]:.0f} | maksordre L{int(r[6][0])} S{int(r[6][1])} nå L{int(r[12][0])} S{int(r[12][1])} swap {r[7]:.0f} stopout {r[8]} {D(r[9])}")
if __name__=='__main__':
    for pn,f,t in(('hele',1595203200,2e9),('2020-23',1595203200,S('2024-01-01')),('2024-nov26',S('2024-01-01'),2e9),('siste 12 mnd',S('2025-11-28'),2e9)):
        print('##',pn)
        for ref in(0,1):
            for N in(1,4,12,24):
                go(f"{'snitt' if ref==0 else 'siste'} sjekk {N}t",f,t,N=N,ref=ref)
            for N in(1,4,24): go(f"{'snitt' if ref==0 else 'siste'} sjekk {N}t stopp10",f,t,N=N,ref=ref,sl=.1)
            go(f"{'snitt' if ref==0 else 'siste'} 4t bare long",f,t,N=4,ref=ref,sides=1);go(f"{'snitt' if ref==0 else 'siste'} 4t bare short",f,t,N=4,ref=ref,sides=2)
            go(f"{'snitt' if ref==0 else 'siste'} 24t maks10",f,t,N=24,ref=ref,maxn=10)
    print('## full margin på begge sider');go('snitt 1t',hedge=0);go('siste 4t',hedge=0,ref=1,N=4)
    print('## start hver 14. dag, 12 mnd')
    for ref in(0,1):
        for N in(1,4,24):
            for sl in(0.,.1):
                for lot in(.01,.03,.1):
                    q=[R1(s,s+365*86400,ref=ref,N=N,sl=sl,lot=lot) for s in np.arange(1595203200,T[-1]-365*86400,14*86400)]
                    z=np.array([x[0]+x[1] for x in q]);e=np.array([x[10] for x in q])
                    print(f"{'snitt' if ref==0 else 'siste'} {N}t stopp {sl} lot {lot}: median {np.median(z):+.0f} dårligste {z.min():+.0f} beste {z.max():+.0f} pluss {100*(z>0).mean():.0f}% | innom -50%: {100*(e<25000).mean():.0f}% stopout {100*np.mean([x[8]>0 for x in q]):.0f}%")
