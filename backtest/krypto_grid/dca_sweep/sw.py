import subprocess,sys,re,concurrent.futures as C,itertools,pandas as pd
G="from=1595000000 start=1000000 InpInitialBalance=1000000 comm=0.0325 spread=0.04 margin=0.3 InpDirection=2 InpTrendEMA=0 InpDailyLossPct=0 InpMaxLossPct=0 InpRiskPercent=0.5 InpMinStepPct=0.3 InpPauseAfterLossMin=60".split()
def run(a):
    sym,kw=a;g=G+([] if sym=='BTC' else ['spread=0.13'])
    o=subprocess.run(['./dca3',f'bin/{sym}.bin']+g+[f'{k}={v}' for k,v in kw.items()],capture_output=True,text=True).stdout
    y=[float(x) for x in re.findall(r'20\d\d:([+-][\d.]+)%',o)]
    return dict(end=float(re.search(r'slutt (-?\d+)',o)[1])/1e4-100,dd=float(re.search(r'DD ([\d.]+)',o)[1]),n=int(re.search(r'handler (\d+)',o)[1]),win=int(re.search(r'vunnet (\d+)',o)[1]),IS=sum(y[:4]),OOS=sum(y[4:]))
def sweep(vars_,fam,syms=('BTC',)):
    jobs=[(n,s,f,{**f,**v}) for n,v in vars_ for s in syms for f in fam]
    with C.ThreadPoolExecutor(4) as p: r=list(p.map(run,[(s,k) for _,s,_,k in jobs]))
    return pd.DataFrame([dict(navn=j[0],sym=j[1],fam=str(tuple(j[2].values())),**x) for j,x in zip(jobs,r)])
def show(d):
    o=list(dict.fromkeys(d.navn));t=d.groupby(['navn','sym']).agg(IS=('IS','median'),OOS=('OOS','median'),end=('end','median'),best=('end','max'),dd=('dd','median'),win=('win','median'),n=('n','median'),pos=('end',lambda x:(x>0).mean()))
    print(t.reindex(o,level=0).round(1).to_string())
fam=[dict(InpStepATR=a,InpMaxDCAOrders=n) for a in(4,8,16) for n in(4,8)]
