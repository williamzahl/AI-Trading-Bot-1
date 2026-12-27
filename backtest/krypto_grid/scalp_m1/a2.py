import pandas as pd,numpy as np
C='nm T perd win pf gross bIS bOOS bY1 aIS aOOS aY1 held worst'.split();K='sig N tn st n hd tr lock hr vx'.split()
d={}
for c in('1','2.5'):
  x=pd.read_csv(f'f1/d_{c}.csv',names=C);x[K]=x.nm.str.split('|',expand=True);x['s']=x.sig+'/'+x.N;d[c]=x
  x['OOSall']=(x.aOOS*1.9+x.aY1)/2.9
  print('kost',c,'begge perioder >0:',round(((x.aIS>0)&(x.OOSall>0)).mean()*100,1),'% ; perd>=5:',((x.perd>=5)).sum(),'herav begge>0',((x.perd>=5)&(x.aIS>0)&(x.OOSall>0)).sum())
x=d['1']
for k in('s','tn','n','tr','lock','hr','vx','hd'):print(k,x.groupby(k)[['perd','win','gross','aIS','OOSall']].median().round(1).T.to_dict())
sh='nm perd win pf gross aIS aOOS aY1 held worst'.split()
for c in d:
  x=d[c];x['m']=x[['aIS','OOSall']].min(axis=1)
  for lab,y in(('alle',x[x['T']>800]),('>=3/dag',x[x.perd>=3]),('>=8/dag',x[x.perd>=8]),('DCA >=2/dag',x[(x.perd>=2)&(x.n!='0')])):print('kost',c,lab,len(y));print(y.sort_values('m',ascending=False).head(8)[sh].to_string())
