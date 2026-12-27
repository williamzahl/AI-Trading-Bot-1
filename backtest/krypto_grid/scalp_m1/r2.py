import sys;sys.path.insert(0,'f1')
from wk import *
import itertools,pandas as pd
G=[L(1,N,tn,st,n,hd,tr,0,2880,hr) for N in(30,60,120,240) for tn in(1,3) for st,n,hd in((3,1,6),(4,1,8),(6,1,12),(4,2,12),(0,0,8)) for tr in(2,3,5) for hr in(0,)]
C='nm T perd win pf gross bIS bOOS bY1 aIS aOOS aY1 held worst'.split();out={}
for c in('0 0','1 0.5','1.5 0.5','2 0.5','2.5 1'):
    o=subprocess.run(['./f1/d',*c.split()],input='\n'.join(G),capture_output=True,text=True).stdout
    out[c]=pd.DataFrame([l.split(',') for l in o.split()],columns=C).set_index('nm').astype(float)
z=pd.concat({c:x[['aIS','aOOS','aY1']].min(axis=1) for c,x in out.items()},axis=1);z['perd']=out['1 0.5'].perd;z['gross']=out['0 0'].gross;z['win']=out['1 0.5'].win
print('andel med pluss i alle tre perioder',{c:round((z[c]>0).mean()*100) for c in out});print(z.sort_values('1 0.5',ascending=False).head(14).round(1).to_string())
print(z.groupby(z.index.str.split('|').str[6]).median().round(1).to_string());print(z.groupby(z.index.str.split('|').str[1]).median().round(1).to_string())
