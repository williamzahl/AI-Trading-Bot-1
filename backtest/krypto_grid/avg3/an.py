import pandas as pd,numpy as np
pd.set_option('display.width',250,'display.max_columns',30)
d=pd.read_pickle('av/g.pkl');d['ra']=d.a/d['add'];d['rb']=d.b/d.bdd;d['rc']=d.c/d.cdd;d['both']=(d.a>0)&(d.b>0);d['all3']=d.both&(d.c>0);d['so']=(d.aso+d.bso)>0
print('andel pluss IS/OOS/begge/alle3',(d.a>0).mean(),(d.b>0).mean(),d.both.mean(),d.all3.mean(),'stopout',d.so.mean())
for k in('ref','step','N','tp','sl','mx',['sd','tf']): print(d.groupby(k)[['a','b','c','ra','rb','rc','both','all3','so']].agg('mean').join(d.groupby(k)[['a','b','c']].median(),rsuffix='_med').round(2))
c='ref step N tp sl mx sd tf a add b bdd c cdd ra rb rc'.split()
t=d[~d.so].sort_values('ra',ascending=False);print(t[c].head(20).round(2));q=t.head(200);print('topp200 IS -> OOS pluss',(q.b>0).mean(),'median',q.b.median(),'12m',(q.c>0).mean(),'korr',d.ra.rank().corr(d.rb.rank()))
for nm,m in(('begge sider',(d.sd==3)&(d.tf==0)),('med trend',d.tf==1),('mot trend',d.tf==2)):
    e=t[m.reindex(t.index)];print(nm);print(e[c].head(8).round(2))
    print(' topp50 OOS pluss',(e.head(50).b>0).mean(),e.head(50).b.median(),e.head(50).c.median())
print('=== naer oppskriften, begge sider, uten filter')
m=d[(d.sd==3)&(d.tf==0)&d.step.isin([.02,.03,.04,.05])&d.tp.isin([.005,.01,.015,.02])&(d.N<=24)]
print(len(m),'IS+',(m.a>0).mean(),'OOS+',(m.b>0).mean(),'begge',m.both.mean(),'alle3',m.all3.mean())
print(m.groupby(['ref','sl'])[['a','b','c','add','bdd','both','so']].agg('mean').round(2))
m=m.assign(s=np.minimum(m.ra,m.rb));print(m.sort_values('s',ascending=False)[c+['so']].head(15).round(2))
print('=== robust: snitt over naboer, min av IS/OOS, alle familier')
ks=['ref','step','N','tp','sl','mx','sd','tf'];L={k:sorted(d[k].unique()) for k in ks[1:5]}
A=d.assign(z=((d.a>0)&(d.b>0)).astype(float),s=np.minimum(d.ra,d.rb)).set_index(ks).sort_index();res=[]
arr={}
for (ref,mx,sd,tf),g in d.assign(s=np.minimum(d.ra,d.rb)).groupby(['ref','mx','sd','tf']):
    v=g.set_index(ks[1:5])
    def cube(x): return v[x].unstack(level=[1,2,3]).values.reshape(*[len(L[k]) for k in ks[1:5]])
    w=v.sort_index().s.values.reshape(*[len(L[k]) for k in ks[1:5]]);bb=((v.sort_index().a>0)&(v.sort_index().b>0)).values.reshape(w.shape)
    for ix in np.ndindex(w.shape):
        sl_=tuple(slice(max(0,i-1),i+2) for i in ix);res.append([ref,mx,sd,tf]+[L[k][i] for k,i in zip(ks[1:5],ix)]+[bb[sl_].mean(),np.median(w[sl_]),w[ix]])
r=pd.DataFrame(res,columns=['ref','mx','sd','tf','step','N','tp','sl','nabo_pluss','nabo_med','egen'])
r=r.merge(d[ks+['a','add','b','bdd','c','cdd','ar','br']],on=ks)
for nm,q in(('alle',r),('begge sider',r[(r.sd==3)]),('begge uten filter',r[(r.sd==3)&(r.tf==0)])):
    print(nm);print(q[q.egen>0].sort_values(['nabo_pluss','nabo_med'],ascending=False).head(10).round(2))
