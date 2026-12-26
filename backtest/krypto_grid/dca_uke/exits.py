from ev import *
base=dict(InpMaxDCAOrders=5,InpSLSteps=1)
L=[('Fast TP 0,5',0,.5,1),('Fast TP 1',0,1,1),('Fast TP 2',0,2,1),('Fast TP 3',0,3,1),('TP1+trail 0,3',1,1,.3),('TP1+trail 1',1,1,1),('TP2+trail 1',1,2,1),('Trail 0,5',2,1,.5),('Trail 1',2,1,1),('Trail 2',2,1,2),('Trail 3',2,1,3),('Trail 4',2,1,4)]
def f(x):
    a,o=stream({**base,'InpExitMode':x[1],'InpTPSteps':x[2],'InpTrailSteps':x[3]})
    if a is None:return x[0],o
    c=1764288000 # 28.11.2025
    k=np.searchsorted(a[:,0],c)
    dd=lambda e:(np.maximum.accumulate(e)-e).max()
    return f"{x[0]:15} hele {a[-1,2]:+.1f} dd {dd(a[:,2]):.1f} | 20-23 {a[np.searchsorted(a[:,0],1704067200),2]:+.1f} | siste 12 mnd {a[-1,2]-a[k,2]:+.1f} dd {dd(a[k:,2]):.1f}"
with C.ThreadPoolExecutor(4) as p:
    for r in p.map(f,L):print(r)
