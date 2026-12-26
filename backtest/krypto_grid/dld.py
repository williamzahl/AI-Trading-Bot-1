import dl,re,os,time,numpy as np,concurrent.futures as C
L=[];mk=''
while 1:
    x=dl.get(f'{dl.B}?prefix=data/spot/monthly/klines/&delimiter=/&marker={mk}').decode()
    q=re.findall(r'<Prefix>(data/spot/monthly/klines/[^<]+/)</Prefix>',x); L+=q
    if '<IsTruncated>true' not in x: break
    mk=q[-1]
S=[l.split('/')[-2] for l in L if l.endswith('USDT/')]
S=[s for s in S if not re.search(r'.{3,}(UP|DOWN|BULL|BEAR)USDT$',s) or s in('JUPUSDT','SUPERUSDT')]
def one(s):
    if os.path.exists(f'k1d/{s}.npy'): return
    ms=[m for m in dl.months(s,'1d') if m>='2020-01']
    if ms: np.save(f'k1d/{s}.npy',np.concatenate([dl.one((s,'1d',m)) for m in ms]))
t=time.time()
with C.ThreadPoolExecutor(48) as p: list(p.map(one,S))
print(len(S),time.time()-t)
