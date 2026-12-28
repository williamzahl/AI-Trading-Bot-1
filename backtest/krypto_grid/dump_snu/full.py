import subprocess,re,sys,numpy as np,concurrent.futures as C
B="from=1595203200 start=50000 spread=0.025 margin=0.5 InpMaxDCAOrders=1 InpSLSteps=2 InpTargetPct=0 InpMaxLossPct=0 InpInitialBalance=50000 verbose=1".split()
def f(v):
    o=subprocess.run(['dp/d','bin/BTC.bin']+B+v.split(),capture_output=True,text=True).stdout
    k={'LONG':'NRM','SHORT':'NRM'};A={('DIP','LONG'):[],('NRM','LONG'):[],('NRM','SHORT'):[]}
    for l in o.split('\n'):
        m=re.search(r'(DIP|NRM)(LONG|SHORT) ny runde',l)
        if m:k[m[2]]=m[1]
        m=re.match(r'(\d+)-(\d+).*?(LONG|SHORT)-runde ferdig, (\d) ordre, resultat (-?[\d.]+)',l)
        if m:A[(k[m[3]],m[3])].append((int(m[1])+(int(m[2])-1)/12,float(m[5])/500))
    s=f"{v or 'dagens':78}"
    for q,x in A.items():
        x=np.array(x).reshape(-1,2);g=lambda a,b:x[(x[:,0]>=a)&(x[:,0]<b),1].sum()
        s+=f"| {q[0][0]}{q[1][0]} n{len(x)} vinn {100*(x[:,1]>0).mean() if len(x) else 0:.0f}% {g(0,2024):+.0f}/{g(2024,2025.9):+.0f}/{g(2025.9,2100):+.0f} "
    T=np.array(sum(A.values(),[]));g=lambda a,b:T[(T[:,0]>=a)&(T[:,0]<b),1].sum();return s+f"|| SUM {g(0,2024):+.0f}/{g(2024,2025.9):+.0f}/{g(2025.9,2100):+.0f}"
if __name__=='__main__':
    with C.ThreadPoolExecutor(4) as p:
        for r in p.map(f,[l.strip() for l in sys.stdin]):print(r,flush=True)
