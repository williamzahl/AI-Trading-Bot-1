import pandas as pd
c='sym tf N det strat buf n win is oos dd mi mo ti to'.split()+[f'y{y}' for y in range(2020,2027)]
nm={'F1':'fade: sweep + close inn','F2':'+RSI','F3':'+veke','F4':'+D1-trend','B0':'brudd: touch','B1':'brudd: close utenfor','B2':'+D1 EMA50-trend','B3':'+TF EMA200','B4':'+ukedag','B5':'+12-21 UTC','B6':'+kropp60%','B7':'+RSI>60'}
R=[]
for s in('BTC','ETH'):
  for k in nm:
    d=pd.read_csv(f'q_{s}_{k}.csv',names=c)
    if k[0]=='B': d=d[d.strat=='brudd trail']
    for w,x in(('alle',d),('ER',d[d.det=='ER<.2'])):
      R.append([s,nm[k],w,len(x),x.n.median(),x.win.median(),x['is'].median(),x.oos.median(),x.mi.median(),x.mo.median(),((x['is']>0)&(x.oos>0)).mean(),x.dd.median(),(x[['is','oos']].sum(axis=1)/x.dd).median()])
print(pd.DataFrame(R,columns='sym regel det k n win is oos mi mo begge dd ret/dd'.split()).round(2).to_string())
