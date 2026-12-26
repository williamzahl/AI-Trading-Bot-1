from sw import *
v=[('TP 0.5 steg',dict(InpExitMode=0,InpTPSteps=.5)),('TP 1 steg',dict(InpExitMode=0,InpTPSteps=1)),('TP 2 steg',dict(InpExitMode=0,InpTPSteps=2))]
v+=[(f'TP1+trail {t}',dict(InpExitMode=1,InpTPSteps=1,InpTrailSteps=t)) for t in(.2,.5,1)]
v+=[(f'bare trail {t}',dict(InpExitMode=2,InpTrailSteps=t)) for t in(.3,.6,1,2,3)]
d=sweep(v,fam);show(d);d.to_csv('sw1.csv');print(d.groupby('fam')[['IS','OOS','dd']].median())
