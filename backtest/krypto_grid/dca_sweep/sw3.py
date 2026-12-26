from sw import *
import sys
T=dict(InpTrendEMA=50)
if sys.argv[1]=='A':
    fam=[dict(InpStepATR=a,InpMaxDCAOrders=n) for a in(8,12,16) for n in(4,8)]
    K=dict(**T,InpBEWhenFull=1,InpWaitBounce=1)
    v=[('TP1',dict(InpExitMode=0)),('TP1+trail .2',dict(InpExitMode=1,InpTrailSteps=.2)),('TP1+trail .5',dict(InpExitMode=1,InpTrailSteps=.5))]+[(f'trail {t}',dict(InpExitMode=2,InpTrailSteps=t)) for t in(1,2,3)]
    v=[(a,{**K,**b}) for a,b in v]
else:
    fam=[dict(InpStepATR=a,InpMaxDCAOrders=n,InpTrailSteps=t,InpExitMode=2) for a in(8,16) for n in(4,8) for t in(1,2)]
    v=[('trend',T),('trend+BE',dict(**T,InpBEWhenFull=1)),('trend+sprett',dict(**T,InpWaitBounce=1)),('trend+BE+sprett',dict(**T,InpBEWhenFull=1,InpWaitBounce=1))]
d=sweep(v,fam,('BTC','ETH') if sys.argv[1]=='A' else ('BTC',));d.to_csv(f'sw3{sys.argv[1]}.csv');show(d)
print(d.pivot_table(index=['navn','sym'],columns='fam',values='end').round(1).to_string())
