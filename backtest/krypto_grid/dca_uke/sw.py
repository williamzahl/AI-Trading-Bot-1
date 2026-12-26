from ev import *
J=[dict(InpExitMode=2,InpStepATR=s,InpMaxDCAOrders=n,InpSLSteps=l,InpTrailSteps=t) for s in(4,6,8,12) for n in(2,3,5) for l in(1,2) for t in(1.5,2,3)]
def f(k):
    a,o=stream(k)
    if a is None:return None
    m={r:mc(a,r) for r in(3,4.4)};R=lambda x,y:a[np.searchsorted(a[:,0],y)-1,2]-a[np.searchsorted(a[:,0],x),2]
    return (m[4.4][0][0],f"steg{k['InpStepATR']} n{k['InpMaxDCAOrders']} sl{k['InpSLSteps']} tr{k['InpTrailSteps']} | sum20-23 {R(0,1704067200):+.0f} 24-26 {R(1704067200,2e9):+.0f} | 3%: {m[3][0]} | 4,4%: alle {m[4.4][0]} 20-23 {m[4.4][1]} 24-26 {m[4.4][2]} siste aar {m[4.4][3]}")
with C.ProcessPoolExecutor(4) as p:
    r=[x for x in p.map(f,J) if x]
for x in sorted(r,reverse=True):print(x[1])
