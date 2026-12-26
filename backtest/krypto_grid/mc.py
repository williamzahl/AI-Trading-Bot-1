import numpy as np,pandas as pd
L=lambda s:pd.read_csv(f'd_{s}.csv',names='t bal eq low nd'.split()).set_index('t')
_L=L
def L(s):
    d=_L(s);d.index=d.index//900*900;return d[~d.index.duplicated()]
B,E,T=L('BTC'),L('ETH'),L('TREND')
def mc(ds,w,tgt,maxd=None,daily=5,tot=10,y0='2020',mind=4):
    j=pd.concat(ds,axis=1,join='inner').ffill();t=j.index.values.astype('int64');a=j.values
    eq=sum(a[:,5*0+4*k+1]*x for k,x in enumerate(w));lo=sum(a[:,4*k+2]*x for k,x in enumerate(w));bal=sum(a[:,4*k]*x for k,x in enumerate(w));nd=sum(a[:,4*k+3] for k in range(len(w)))
    k0=sum(10000*x for x in w);eq=(eq-k0)/100;lo=(lo-k0)/100;bal=(bal-k0)/100   # % av 10k
    day=(t+3600)//86400;first=np.r_[True,day[1:]!=day[:-1]];db=np.where(first,np.r_[bal[0],bal[:-1]],np.nan);db=pd.Series(db).ffill().values
    ud=np.unique(day);st=[np.searchsorted(day,d) for d in ud[::3]];ys=pd.to_datetime(t,unit='s').year.values
    out=[]
    for s in st:
        if ys[s]<int(y0):continue
        n=len(t)-s if maxd is None else min(len(t)-s,maxd*96)
        if maxd and n<maxd*96 or n<96*30 and not maxd:continue
        e=eq[s:s+n]-eq[s];l=lo[s:s+n]-eq[s];b=db[s:s+n]-eq[s]
        dd=l-np.where(day[s:s+n]==day[s],0,b)
        bad=np.flatnonzero((dd<=-daily)|(l<=-tot));good=np.flatnonzero(e>=tgt)
        x=bad[0] if len(bad) else 10**9;g=good[0] if len(good) else 10**9
        if g<x: out.append((1,g/96))
        elif x<10**9: out.append((0,x/96))
        else: out.append((2,0))
    if not out: print('tom',len(t),len(st),y0,maxd,ys[:3])
    o=np.array(out);r=o[:,0];return dict(n=len(o),best=round(100*(r==1).mean()),brudd=round(100*(r==0).mean()),ikkeferdig=round(100*(r==2).mean()),dager=round(np.median(o[r==1,1])) if (r==1).any() else None,e=0)
rows=[]
for nm,ds,m in(('RANGE BTC',[B],1),('RANGE BTC+ETH',[B,E],2),('TREND BTC',[T],1)):
    for r in(1,2,3):
        for y in('2020','2024'):
            rows.append((nm,r,y,'10% uten frist')+tuple(mc(ds,[r]*m,10,y0=y).values())[:5])
        for d in(14,30): rows.append((nm,r,'2020',f'5% paa {d}d')+tuple(mc(ds,[r]*m,5,d).values())[:5])
print(pd.DataFrame(rows,columns='bot risiko% fra maal n bestaar brudd ikkeferdig mediandager'.split()).to_string())
