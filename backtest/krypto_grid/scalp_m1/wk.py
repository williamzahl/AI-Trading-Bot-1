import numpy as np,subprocess,sys,numba as nb,concurrent.futures as C,os
@nb.njit(cache=True)
def sim(t,bal,eq,lo,st,N,lev,tgt,dl,tl):
    r=np.zeros((len(st),2))
    for q in range(len(st)):
        s=st[q];off=0.;e0=eq[s]*lev;day=-1;db=0.;fz=False;prev=0.;r[q,0]=0
        for i in range(s,min(s+N,len(t))):
            d=int((t[i]+3600)//86400);x=eq[i]*lev-e0
            if d!=day:
                if fz: off=prev-x; fz=False   # fortsetter fra frosset nivaa
                day=d;db=bal[i-1]*lev-e0+off if i>s else 0.
            if fz: continue
            y=x+off;l=lo[i]*lev-e0+off
            if l<=-tl: r[q,0]=2;r[q,1]=(i-s)/288;break
            if y>=tgt: r[q,0]=1;r[q,1]=(i-s)/288;break
            if l-db<=-dl: fz=True;prev=db-dl
    return r
def ev(line,c,lev=1.6,days=(7,30)):
    f=f'/dev/shm/x{os.getpid()}.csv';o=subprocess.run(['./f1/d',*c.split(),f],input=line,capture_output=True,text=True,env={**os.environ,'OMP_NUM_THREADS':'1'}).stdout.strip()
    a=np.loadtxt(f,delimiter=',');os.remove(f);t=a[:,0];st=np.flatnonzero(((t//300)%288==0)&(t>1595203200)&(t<t[-1]-7*86400));y=t[st]
    r=sim(t,a[:,1],a[:,2],a[:,3],st,7*288,lev,10.,4.5,9.5);R=sim(t,a[:,1],a[:,2],a[:,3],st,400*288,lev,10.,4.5,9.5)
    g=lambda m:'%d/%d'%(100*(r[m,0]==1).mean(),100*(r[m,0]==2).mean())
    e=a[:,2]*lev;dd=(np.maximum.accumulate(e)-e).max();z=o.split(',')
    return f"{z[0]:28} {float(z[2]):5.2f}/dag vinn {float(z[3]):.0f}% uke {g(y>0)} | 20-23 {g(y<1704067200)} 24-26 {g(y>=1704067200)} siste {g(y>=1764288000)} | slutt {100*(R[:,0]==1).mean():.0f}/{100*(R[:,0]==2).mean():.0f} med {np.median(R[R[:,0]==1,1]):.0f}d | aar% {[round(float(v)*lev) for v in z[9:12]]} dd {dd:.0f}"
def run(J):
    with C.ProcessPoolExecutor(4) as p:
        for c,r in zip([j[1] for j in J],p.map(ev,*zip(*J))):print(c.ljust(6),r)
def L(sig,N,tn,st,n,hd,tr,lock=0,mx=2880,hr=0,vx=0,natt=0,pause=0):
    return f"{sig}|{N}|{tn}|{st}|{n}|{hd}|{tr}|{lock}|{hr}|{vx}|{natt} {sig} {N} {tn} {st} {n} {hd} {tr} {lock} {mx} {hr} {vx} {natt} {pause}"
