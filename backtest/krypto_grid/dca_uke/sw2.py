import ev;from ev import *
b=dict(InpExitMode=2,InpStepATR=4,InpMaxDCAOrders=2,InpSLSteps=1,InpTrailSteps=2)
V=[{},dict(InpStepATR=3),dict(InpStepATR=5),dict(InpStepATR=3,InpMinStepPct=.15),dict(InpStepATR=2,InpMinStepPct=.15,InpTrailSteps=3),dict(InpStepATR=2,InpMinStepPct=.15,InpTrailSteps=4),dict(InpStepATR=3,InpTrailSteps=3),dict(InpTrailSteps=2.5),dict(InpTrailSteps=4),dict(InpStepATR=5,InpTrailSteps=3),dict(InpMaxDCAOrders=1),dict(InpMaxDCAOrders=1,InpStepATR=6),dict(InpSLSteps=1.5),dict(InpSLSteps=.5),dict(InpTrendEMA=30),dict(InpTrendEMA=80),dict(InpTrendEMA=0),dict(InpPauseAfterLossMin=5),dict(InpPauseAfterLossMin=240),dict(spread=.05),dict(spread=.05,InpTrailSteps=3),dict(InpMinStepPct=.4),dict(InpMinStepPct=.5),dict(InpLotScaleMult=1.5),dict(InpExitMode=0,InpTPSteps=3),dict(InpExitMode=0,InpTPSteps=5),dict(InpExitMode=1,InpTPSteps=2)]
def f(v):
    a,o=stream({**b,**v})
    if a is None:return str(v)+o
    e=a[:,2];R=lambda x,y:e[np.searchsorted(a[:,0],y)-1]-e[np.searchsorted(a[:,0],x)]
    yrs=[1609459200,1640995200,1672531200,1704067200,1735689600,1767225600,2e9];p=0;ys=[]
    for y in yrs:ys.append(f"{R(p,y):+.0f}");p=y
    m=[mc(a,r) for r in(3,4,4.4)]
    return f"{str(v):60} {' '.join(ys)} | {m[0][0]} {m[1][0]} {m[2][0]} 24-26 {m[2][2]} siste {m[2][3]}"
with C.ProcessPoolExecutor(4) as p:
    for x in p.map(f,V):print(x)
