from ev import *
b=dict(InpMaxDCAOrders=2,InpSLSteps=1,InpStepATR=3)
L=[('Fast TP 1',0,1,1),('Fast TP 2',0,2,1),('Fast TP 3',0,3,1),('TP2+trail 1',1,2,1),('TP3+trail 1',1,3,1),('Trail 1',2,1,1),('Trail 2',2,1,2),('Trail 3',2,1,3),('Trail 4',2,1,4)]
def f(x):
    a,o=stream({**b,'InpExitMode':x[1],'InpTPSteps':x[2],'InpTrailSteps':x[3]});e=a[:,2];k=np.searchsorted(a[:,0],1764288000);return f"{x[0]} hele {e[-1]:+.0f} siste12 {e[-1]-e[k]:+.0f}"
with C.ThreadPoolExecutor(4) as p:
    for r in p.map(f,L):print(r)
