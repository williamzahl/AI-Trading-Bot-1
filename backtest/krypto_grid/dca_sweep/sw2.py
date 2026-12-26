from sw import *
import sys
fam=[dict(InpStepATR=a,InpMaxDCAOrders=n,**e) for a in(8,16) for n in(4,8) for e in(dict(InpExitMode=1,InpTrailSteps=.2),dict(InpExitMode=2,InpTrailSteps=2))]
A=[('uten triks',{}),('vent på sprett',dict(InpWaitBounce=1)),('range ER<.04',dict(InpMaxER=.04)),('range ER<.08',dict(InpMaxER=.08)),('BE full trapp',dict(InpBEWhenFull=1)),('maks 24t',dict(InpMaxHours=24)),('maks 72t',dict(InpMaxHours=72))]
B=[('pause 0',dict(InpPauseAfterLossMin=0)),('pause 1440',dict(InpPauseAfterLossMin=1440)),('trend EMA50 D1',dict(InpTrendEMA=50)),('trend EMA200 D1',dict(InpTrendEMA=200)),('lot x1.4',dict(InpLotScaleMult=1.4)),('stopp 1 steg',dict(InpSLSteps=1)),('stopp 4 steg',dict(InpSLSteps=4))]
d=sweep(A if sys.argv[1]=='A' else B,fam);d.to_csv(f'sw2{sys.argv[1]}.csv');show(d)
