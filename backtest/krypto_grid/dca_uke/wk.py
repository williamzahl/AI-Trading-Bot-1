# Kjører selve EA-en fra mange startdatoer: mål / full stopp / uferdig, med ekte vakter
import sys,subprocess,re,numpy as np,concurrent.futures as C,os,calendar,time
a=np.fromfile('bin/BTC.bin').reshape(-1,5);T=a[:,0];H=120
S0=1595203200
def one(x):
    s,ops=x;f=f'/dev/shm/w{os.getpid()}.bin';i,j=np.searchsorted(T,[s-170*86400,s+H*86400]);a[i:j].tofile(f)
    o=subprocess.run(['./dca4',f,f'from={s}','start=50000','spread=0.025','margin=0.1','verbose=1']+ops,capture_output=True,text=True).stdout
    r=[0,H,0,0.]
    for m in re.finditer(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) WZ_DCA KONTOVAKT: (\S+)',o):
        d=(calendar.timegm(time.strptime(m[1],'%Y-%m-%d %H:%M:%S'))-7200-s)/86400
        if m[2]=='dagstap':r[2]+=1
        elif r[0]==0:r[0]=1 if m[2]=='målet' else 2;r[1]=d
    w=[float(z) for z in re.findall(r'resultat (-?[\d.]+)',o)];r[3]=min(w or [0])
    dy=len({z[:10] for z in re.findall(r'(\S+ \S+) WZ_DCA: \w+ (?:ny runde|påfyll)',o)});r.append(dy);r.append(s);return r
def go(ops,step=2,pool=None):
    st=np.arange(S0,int(T[-1])-8*86400,step*86400)
    q=np.array(list(pool.map(one,[(int(s),ops) for s in st],chunksize=8)));yr=q[:,5]/31557600+1970
    def f(m,d):
        z=q[m];return tuple(round(100*((z[:,0]==k)&(z[:,1]<=d)).mean()) for k in(1,2))
    A=yr>0;full=q[:,5]<T[-1]-H*86400
    return dict(n=len(q),u7=f(A,7),is7=f(yr<2024,7),oos7=f(yr>=2024,7),aar7=f(yr>=2025.905,7),d14=f(A,14),slutt=f(full,H),med=round(np.median(q[(q[:,0]==1),1]),1),verste=q[:,3].min(),dagstopp7=0)
if __name__=='__main__':
    V=[v.split() for v in (sys.argv[1:] or [''])]
    with C.ProcessPoolExecutor(4) as p:
        for v in V:print(' '.join(v) or 'standard',go(v,int(os.environ.get('ST',4)),p),flush=True)
