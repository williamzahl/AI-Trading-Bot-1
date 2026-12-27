import pandas as pd
C='nm T perd win pf gross net IS OOS Y1'.split();K='sig N k st tr hr tn vx py'.split()
d={c:pd.read_csv(f'f1/r_{c}.csv',names=C) for c in('0','1','2.5')}
for c in d: d[c][K]=d[c].nm.str.split('|',expand=True)
z=d['0']
print('andel netto>0 i begge perioder:',{c:round(((d[c].IS>0)&(d[c].OOS>0)&(d[c]['T']>300)).mean()*100,1) for c in d})
print(z.groupby('sig')[['perd','win','gross']].median().round(2));
for k in K[1:]:print(k,z[z.sig=='brudd'].groupby(k).gross.mean().round(2).to_dict(),'| mom',z[z.sig=='mom'].groupby(k).gross.mean().round(2).to_dict())
for c in('1','2.5'):
  x=d[c];x=x[(x['T']>1000)]
  print('kost',c,'topp etter IS');print(x.sort_values('IS',ascending=False).head(12)[C].round(2).to_string())
  y=x[(x[['IS','OOS']]>0).all(axis=1)];print('begge>0:',len(y),'av',len(x));print(y.assign(m=y[['IS','OOS']].min(axis=1)*y.perd).sort_values('m',ascending=False).head(15)[C+['m']].round(2).to_string())
