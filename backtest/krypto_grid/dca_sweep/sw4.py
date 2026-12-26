from sw import *
B=dict(InpTrendEMA=50,InpExitMode=2,InpStepATR=8,InpMaxDCAOrders=4,InpTrailSteps=2)
v=[('valgt',{}),('steg 6',dict(InpStepATR=6)),('steg 10',dict(InpStepATR=10)),('3 påfyll',dict(InpMaxDCAOrders=3)),('5 påfyll',dict(InpMaxDCAOrders=5)),('6 påfyll',dict(InpMaxDCAOrders=6)),('trail 1.5',dict(InpTrailSteps=1.5)),('trail 2.5',dict(InpTrailSteps=2.5)),('trail 3',dict(InpTrailSteps=3)),
('M15 likt antall ATR',dict(InpSignalTF=15)),('M30 likt antall ATR',dict(InpSignalTF=30)),('M15 samme steg',dict(InpSignalTF=15,InpStepATR=4.6)),('M30 samme steg',dict(InpSignalTF=30,InpStepATR=3.3)),('EMA 30',dict(InpTrendEMA=30)),('EMA 80',dict(InpTrendEMA=80)),('stopp 3 steg',dict(InpSLSteps=3)),('stopp 1 steg',dict(InpSLSteps=1)),('pause 24t',dict(InpPauseAfterLossMin=1440)),('minstesteg 0.5',dict(InpMinStepPct=.5))]
d=sweep(v,[B],('BTC','ETH'));print(d.drop(columns='fam').round(1).to_string())
