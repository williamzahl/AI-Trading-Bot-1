import sys,subprocess,re,numpy as np,concurrent.futures as C,os,hashlib,itertools
B="from=1595000000 start=1000000 InpInitialBalance=1000000 spread=0.025 margin=0.0001 InpDailyLossPct=0 InpMaxLossPct=0 InpRiskPercent=1 tester=1".split()
def stream(kw):
    k=' '.join(f'{a}={b}' for a,b in sorted(kw.items()));h='w3/'+hashlib.md5(k.encode()).hexdigest()[:10]+'.npy'
    if not os.path.exists(h):
        f=h+'.csv';o=subprocess.run(['./dca3','bin/BTC.bin']+B+k.split()+[f'dump={f}'],capture_output=True,text=True).stdout
        if 'slutt' not in o:return None,o
        a=np.loadtxt(f,delimiter=',',usecols=(0,1,2,3));os.remove(f);a[:,1:]=a[:,1:]/1e4-100;np.save(h,a)
    return np.load(h),''
def mc(a,r,tgt=10.,days=7,dl=5.,tl=10.,y=None):
    t=a[:,0].astype('int64');bal,eq,lo=a[:,1]*r,a[:,2]*r,a[:,3]*r
    day=(t+3600)//86400;fi=np.flatnonzero(np.r_[True,day[1:]!=day[:-1]]);res=[];N=days*96
    cnt=np.diff(np.r_[fi,len(t)]);db=np.repeat(np.maximum(bal[np.maximum(fi-1,0)],-1e9),cnt)
    for s in fi:
        if s+N>len(t):break
        e0=eq[s];e=eq[s:s+N]-e0;l=lo[s:s+N]-e0;d=np.minimum(db[s:s+N]-e0,1e9);d[:cnt[np.searchsorted(fi,s)]]=0
        g=np.argmax(e>=tgt) if (e>=tgt).any() else N;bb=(l<=-tl)|(l-d<=-dl);b=np.argmax(bb) if bb.any() else N
        res.append((t[s],1 if g<b else 2 if b<N else 0))
    q=np.array(res);yr=q[:,0]/31557600+1970
    f=lambda m:(round(100*(q[m,1]==1).mean()),round(100*(q[m,1]==2).mean()))
    al=np.ones(len(q),bool);return f(al),f(yr<2024),f(yr>=2024),f(yr>=2025.905)
def ret(a,t0=0):
    m=a[:,0]>=t0;e=a[m,2];return e[-1]-(e[0] if t0 else 0)
