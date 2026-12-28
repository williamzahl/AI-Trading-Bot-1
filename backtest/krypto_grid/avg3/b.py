from a import *
S=lambda s:datetime.strptime(s,'%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp()
V={'snitt trail2/1':dict(),'snitt trail3/2':dict(tp=.03,tr=.02),'snitt TP3':dict(ex=0,tp=.03),'snitt trail2/1 stopp10':dict(sl=.1),'snitt trail2/1 stopp20':dict(sl=.2),'siste trail2/1':dict(ref=1),'siste trail2/1 stopp10':dict(ref=1,sl=.1)}
for pn,f,t in(('2020-07..2023',S('2020-07-20'),S('2024-01-01')),('2024..nov26',S('2024-01-01'),2e9),('siste 12 mnd',S('2025-11-28'),2e9),('start topp nov21, 14 mnd',S('2021-11-08'),S('2023-01-08'))):
    print('##',pn)
    for n,k in V.items(): go(n,f,t,**k)
print('## H1-tolkning (sjekk bare ved timeslutt)')
go('snitt H1',h1=1);go('siste H1',ref=1,h1=1)
print('## større lot, hele perioden og siste 12 mnd')
for lot in(.01,.02,.03,.05,.1,.2,.5):
    for n in('snitt trail2/1','snitt trail2/1 stopp10','siste trail2/1','siste trail2/1 stopp10'):
        go(f'{lot} {n}',lot=lot,**V[n]);
    go(f'{lot} snitt trail2/1 12mnd',S('2025-11-28'),lot=lot)
    go(f'{lot} siste trail2/1 12mnd',S('2025-11-28'),lot=lot,ref=1)
print('## start hver 14. dag, 12 mnd frem: sluttresultat inkl åpent')
for n in('snitt trail2/1','snitt trail2/1 stopp10','snitt trail2/1 stopp20','siste trail2/1','siste trail2/1 stopp10'):
    for lot in(.01,.03,.1,.5):
        R=[];Q=[];X=[]
        for s in np.arange(1595203200,T[-1]-365*86400,14*86400):
            i0,i1=np.searchsorted(T,[s,s+365*86400]);p=dict(bal0=50000.,lot=lot,step=.03,gap=60,ref=0,drop=0.,ex=1,tp=.02,tr=.01,sl=0.,maxn=100000,h1=0);p.update(V[n])
            r=run(T,O,H,L,C,top,i0,i1,*[p[q] for q in 'bal0 lot step gap ref drop ex tp tr sl maxn h1'.split()]);R.append(r[0]+r[1]);Q.append(r[10]);X.append(r[7]>0)
        R=np.array(R);Q=np.array(Q);print(f"{n:26} lot {lot}: n {len(R)} median {np.median(R):+8.0f} dårligste {R.min():+8.0f} beste {R.max():+8.0f} i pluss {100*(R>0).mean():.0f}% | egenkapital under 45k: {100*(Q<45000).mean():.0f}% under 25k: {100*(Q<25000).mean():.0f}% stopout {100*np.mean(X):.0f}%")
