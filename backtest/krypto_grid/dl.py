import urllib.request as U,urllib.error as UE,re,sys,os,io,zipfile,concurrent.futures as C,time
import numpy as np
B='https://s3-ap-northeast-1.amazonaws.com/data.binance.vision'
def get(u):
    for i in range(12):
        try: return U.urlopen(u,timeout=40).read()
        except UE.HTTPError as e:
            if e.code==404: return None
            time.sleep(1+i)
        except Exception: time.sleep(1+i)
    raise SystemExit('fail '+u)
def months(sym,tf):
    x=get(f'{B}?prefix=data/spot/monthly/klines/{sym}/{tf}/').decode()
    return sorted(set(re.findall(rf'{sym}-{tf}-(20\d\d-\d\d)\.zip<',x)))
def one(a):
    s,tf,m=a
    b=get(f'{B}/data/spot/monthly/klines/{s}/{tf}/{s}-{tf}-{m}.zip')
    z=zipfile.ZipFile(io.BytesIO(b)); t=z.read(z.namelist()[0]).decode()
    if t[0]=='o': t=t.split('\n',1)[1]
    a=np.array([r.split(',')[:8] for r in t.strip().split('\n')],dtype=float)
    ts=a[:,0]; ts=np.where(ts>1e14,ts/1e6,ts/1e3)
    return np.c_[ts,a[:,1:5],a[:,7]]
def sym(s,tf,start,out,p):
    f=f'{out}/{s}.npy'
    if os.path.exists(f): return
    ms=[m for m in months(s,tf) if m>=start]
    if not ms: return
    np.save(f,np.concatenate(list(p.map(one,[(s,tf,m) for m in ms]))))
if __name__=='__main__':
    tf,out=sys.argv[1:3]; t=time.time()
    with C.ThreadPoolExecutor(12) as p:
        if sys.argv[3]=='ALL':
            L=[];mk=''
            while 1:
                x=get(f'{B}?prefix=data/spot/monthly/klines/&delimiter=/&marker={mk}').decode()
                q=re.findall(r'<Prefix>(data/spot/monthly/klines/[^<]+/)</Prefix>',x); L+=q
                if '<IsTruncated>true' not in x: break
                mk=q[-1]
            S=[l.split('/')[-2] for l in L if l.endswith('USDT/')]
            S=[s for s in S if not re.search(r'(UP|DOWN|BULL|BEAR)USDT$',s) or s in('JUPUSDT','SUPERUSDT')]
        else: S=sys.argv[3].split(',')
        print(len(S))
        for s in S: sym(s,tf,'2020-01',out,p)
    print('done',time.time()-t)
