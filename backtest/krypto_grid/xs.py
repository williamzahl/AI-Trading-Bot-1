import numpy as np,pandas as pd,glob,os,re
bad={'USDC','BUSD','TUSD','USDP','PAX','FDUSD','DAI','EUR','GBP','AUD','USDS','USDSB','UST','USTC','SUSD','AEUR','EURI','XUSD','USD1','BFUSD','USDE','RLUSD','PAXG','XAUT','WBTC','WBETH','BNSOL','WBTC','TRY','BRL','RUB','UAH','NGN','BIDR','IDRT','VAI','U','KGST','USDF','PYUSD'}
O,C,V={}, {}, {}
for f in glob.glob('k1d/*.npy'):
    s=os.path.basename(f)[:-8]
    if s in bad: continue
    a=np.load(f); i=pd.to_datetime(a[:,0],unit='s').normalize(); 
    k=~i.duplicated(); O[s]=pd.Series(a[k,1],i[k]);C[s]=pd.Series(a[k,4],i[k]);V[s]=pd.Series(a[k,5],i[k])
O,C,V=[pd.DataFrame(x).sort_index() for x in(O,C,V)]
O,C,V=[x.asfreq('D') for x in(O,C,V)]
pd.to_pickle((O,C,V),'daily.pkl')
r=C.pct_change(fill_method=None)
liq=V.rolling(30,min_periods=30).mean()
rank=liq.rank(axis=1,ascending=False)
sd=r.rolling(30).std().median()
print('universe',C.shape,'low-vol suspects',[s for s in C if r[s].std()<0.012])
uni=(rank<=60)&C.notna()
nxt=r.shift(-1)   # signal at close t, hold t->t+1 (24/7, close=next open)
nxt=nxt.clip(upper=3)
btc=C['BTC']; up=btc>btc.ewm(span=200,adjust=False).mean()
rows=[]
def port(sig,H,n,side,cost,swap,filt=None):
    w=pd.DataFrame(0.,C.index,C.columns)
    s=sig.where(uni); rk=s.rank(axis=1,ascending=(side=='low'))
    w=((rk<=n)/n).astype(float)
    if filt is not None: w=w.mul(filt.astype(float),axis=0)
    w=w.rolling(H).mean().fillna(0)
    to=w.diff().abs().sum(axis=1)
    return (w*nxt.fillna(0)).sum(axis=1)-to*cost/2-w.sum(axis=1)*swap/360
def st(x,a,b):
    x=x[a:b]; e=x.cumsum(); return x.mean()*365*100, x.mean()/x.std()*365**.5 if x.std()>0 else 0,(e.cummax()-e).max()*100
base=(uni.div(uni.sum(axis=1),axis=0)*nxt.fillna(0)).sum(axis=1)
def add(nm,x): rows.append([nm]+[round(v,2) for v in st(x,'2020-07','2023')+st(x,'2024','2026-11')])
add('alle 60 likt (ingen kost)',base); add('BTC kjøp og hold',nxt['BTC'])
for L in(1,3,7,14,30):
  for H in(1,3,7):
    for side in('low','high'):
      add(f'{"falt" if side=="low" else "steget"} mest {L}d, hold {H}d, topp5, kost.3 uten swap',port(C.pct_change(L,fill_method=None),H,5,side,.003,0))
for L in(1,3,7,30):
  for side in('low','high'):
    add(f'{side} {L}d hold3 + BTC>EMA200, uten swap',port(C.pct_change(L,fill_method=None),3,5,side,.003,0,up))
    add(f'{side} {L}d hold3 + BTC>EMA200, swap22.5',port(C.pct_change(L,fill_method=None),3,5,side,.003,.225,up))
print(pd.DataFrame(rows,columns='navn IS%aar ISsharpe ISdd OOS%aar OOSsharpe OOSdd'.split()).to_string())
