import pandas as pd
c='sym tf N det strat buf n win is oos dd mi mo ti to'.split()+[f'y{y}' for y in range(2020,2027)]
pd.set_option('display.width',240,'display.max_columns',40,'display.max_rows',300)
for f in('BTC0','BTC','ETH'):
    d=pd.read_csv(f'r_{f}.csv',names=c);d['both']=(d['is']>0)&(d.oos>0)
    print(f);g=d.groupby(['strat','det']);print(g.agg(k=('n','size'),n=('n','median'),win=('win','median'),is_=('is','median'),oos=('oos','median'),mi=('mi','median'),mo=('mo','median'),both=('both','mean')).round(2).to_string())
    if f=='BTC0':continue
    x=d[d.both].sort_values('to',ascending=False);print(len(x),len(d));print(x.head(25).to_string())
