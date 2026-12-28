from a import *
S=lambda s:datetime.strptime(s,'%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp()
for nm,f,t in(('apr-jul 2021','2021-04-14','2021-07-21'),('nov 2021-nov 2022','2021-11-08','2022-11-22'),('jan-jun 2026 (siste 12 mnd fall)','2026-01-01','2026-07-01'),('okt 2025-nov 2026','2025-10-06','2026-11-28')):
    i0,i1=np.searchsorted(T,[S(f),S(t)]);print('##',nm,'BTC',O[i0],'lavest',L[i0:i1].min())
    for n,k in(('snitt',{}),('snitt stopp10',dict(sl=.1)),('siste',dict(ref=1)),('siste stopp10',dict(ref=1,sl=.1))): go(n,S(f),S(t),**k)
