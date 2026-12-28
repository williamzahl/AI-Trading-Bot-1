from ls import *
from multiprocessing import Pool
PP=[('hele',1595203200,2e9),('2020-23',1595203200,S('2024-01-01')),('2024-nov26',S('2024-01-01'),2e9),('12 mnd',S('2025-11-28'),2e9)]
V={'A oppskriften (1t,1%)':dict(),'B snitt 3% 12t 1% stopp10':dict(N=12,sl=.1),'C siste 3% 12t 1% stopp10':dict(N=12,sl=.1,ref=1),'D snitt 4% 24t 2% stopp10':dict(N=24,sl=.1,step=.04,tp=.02),'E snitt 2% 2t 3% stopp5 trend maks10':dict(step=.02,N=2,tp=.03,sl=.05,maxn=10,tf=1)}
def one(n):
    o=[f'### {n}'];k=V[n];N=k.get('N',1)
    for p,f,t in PP:
        Z=[R1(f,t,**{**k,'ph':ph}) for ph in range(0,60*N,max(15,60*N//12))]
        z=np.array([x[0]+x[1] for x in Z]);o.append(f"{p:11} normal {z[0]:+.0f} fall {Z[0][11]:.0f} ordre {Z[0][6]} swap {Z[0][7]:.0f} | andre klokkeslett: median {np.median(z):+.0f} fra {z.min():+.0f} til {z.max():+.0f}, pluss {(z>0).sum()}/{len(z)}")
    for lot in(.01,.05,.1,.3):
        q=[R1(s,s+365*86400,lot=lot,**k) for s in np.arange(1595203200,T[-1]-365*86400,14*86400)];z=np.array([x[0]+x[1] for x in q]);e=np.array([x[10] for x in q])
        r=R1(1595203200,2e9,lot=lot,**k)
        o.append(f"lot {lot}: 12 mnd median {np.median(z):+.0f} dårligst {z.min():+.0f} best {z.max():+.0f} pluss {100*(z>0).mean():.0f}% halvert {100*(e<25000).mean():.0f}% stopout {100*np.mean([x[8]>0 for x in q]):.0f}% | hele perioden {r[0]+r[1]:+.0f} fall {r[11]:.0f}")
    return '\n'.join(o)
if __name__=='__main__':
    R1(1595203200,1.6e9)
    with Pool(4) as p:
        for x in p.imap(one,V): print(x,flush=True)
