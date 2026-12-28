from ls import *
import itertools,time
from multiprocessing import Pool
h=(T//3600).astype(int);st=np.r_[0,np.nonzero(np.diff(h))[0]+1];en=np.r_[st[1:],len(T)]-1
hT=h[st]*3600.;hH=np.maximum.reduceat(H,st);hL=np.minimum.reduceat(L,st);hC=C[en];hTR=TR[st]
P=[(1595203200,S('2024-01-01')),(S('2024-01-01'),2e9),(S('2025-11-28'),2e9)];IX=[tuple(np.searchsorted(hT,p)) for p in P]
G=list(itertools.product((0,1),(.015,.02,.03,.04,.05,.07),(1,2,4,8,12,24,48),(.005,.01,.015,.02,.03,.05),(0.,.05,.1,.15,.2,.3),(5,10,1e9),((3,0),(1,0),(2,0),(3,1),(3,2))))
def f(g):
    ref,step,N,tp,sl,mx,(sd,tf)=g;o=[]
    for a_,b_ in IX:
        r=run(hT,hH,hL,hC,a_,b_,50000.,.01,step,N,ref,tp,sl,mx,sd,1,60.,tf,hTR);o+=[r[0]+r[1],r[11],r[8],r[3].sum(),r[4].sum()]
    return [ref,step,N,tp,sl,mx,sd,tf]+o
if __name__=='__main__':
    t=time.time();f(G[0])
    with Pool(4) as p: X=p.map(f,G,chunksize=500)
    d=pd.DataFrame(X,columns='ref step N tp sl mx sd tf a add aso ar aw b bdd bso br bw c cdd cso cr cw'.split());d.to_parquet('av/g.pq') if 0 else d.to_pickle('av/g.pkl')
    print(len(d),time.time()-t)
