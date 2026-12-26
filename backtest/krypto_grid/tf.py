import numpy as np,pandas as pd,sys
O,C,V=pd.read_pickle('daily.pkl')
maj='BTC ETH SOL XRP BNB ADA DOGE LTC LINK AVAX DOT BCH'.split()
sp={'BTC':.00025,'ETH':.0013}
C=C[maj]; r=C.pct_change(fill_method=None); vol=r.rolling(30).std()*365**.5
def sig(k,n):
    if k=='ema': return np.sign(C-C.ewm(span=n,adjust=False,min_periods=n).mean())
    if k=='mom': return np.sign(C/C.shift(n)-1)
    if k=='don':
        h=C.rolling(n).max();l=C.rolling(n).min();lx=C.rolling(n//2).min();hx=C.rolling(n//2).max()
        out=pd.DataFrame(0.,C.index,C.columns)
        for s in C:
            p=0;a=C[s].values;H=h[s].values;L=l[s].values;LX=lx[s].values;HX=hx[s].values;o=np.zeros(len(a))
            for i in range(len(a)):
                if np.isnan(H[i]): continue
                if p>0 and a[i]<=LX[i]: p=0
                if p<0 and a[i]>=HX[i]: p=0
                if a[i]>=H[i]: p=1
                elif a[i]<=L[i]: p=-1
                o[i]=p
            out[s]=o
        return out
def run(S,mode,swap,syms):
    if mode=='L': S=S.clip(lower=0)
    if mode=='S': S=S.clip(upper=0)
    w=(S*(.2/vol).clip(upper=1))[syms].fillna(0)   # 20 % vol per coin, max 1x
    w=w.where((w-w.shift()).abs()>.0,w)
    # rebalance only on signal change: hold entry size
    ss=S[syms].fillna(0); ch=ss.ne(ss.shift()); w=w.where(ch).ffill().fillna(0)*(ss!=0)
    c=pd.Series({s:sp.get(s,.003) for s in syms})
    pl=w.shift()*r[syms]-w.diff().abs()*c/2
    if swap: pl-=w.shift().clip(lower=0)*.225/360-(-w.shift().clip(upper=0))*.075/360
    return pl.mean(axis=1), int(ch.sum().sum())
def st(x,a,b): x=x[a:b];e=x.cumsum();return [round(x.mean()*36500,1),round(x.mean()/x.std()*365**.5,2) if x.std()>0 else 0,round((e.cummax()-e).max()*100,1)]
rows=[]
for nm,sy in(('BTC',['BTC']),('BTC+ETH',['BTC','ETH']),('12 mynter',maj)):
  for k,ns in(('ema',(20,50,100,200)),('mom',(20,50,100)),('don',(20,50,100))):
    for n in ns:
      S=sig(k,n)
      for m in('B','L','S'):
        x,t=run(S,m,True,sy); y,_=run(S,m,False,sy)
        rows.append([nm,k,n,m,t]+st(x,'2020-07','2023')+st(x,'2024','2026-11')+st(y,'2024','2026-11')[:2])
d=pd.DataFrame(rows,columns='univ typ n mode trades IS ISsh ISdd OOS OOSsh OOSdd OOSnoswap sh_ns'.split())
print(d.to_string())
