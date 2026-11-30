import pandas as pd, sys
c = pd.read_csv('/mnt/project-files/pine/SMT-X1R_kontrollhandler_nov2026.csv')
c['k'] = c.entry_oslo.str[4:]
p = pd.read_csv(sys.argv[1] if len(sys.argv)>1 else 'py_trades.csv')
p['k'] = p.entry_oslo
p['dir'] = p.bull.map({True:'KJØP', False:'SALG'})
m = c.merge(p, on='k', how='outer', suffixes=('_pine','_py'), indicator=True)
both = m[m._merge=='both']
print('pine', len(c), 'py', len(p[p.k>=c.k.min()]), 'matched time', len(both))
ok = both[(both.retning==both.dir) & ((both.entry_pine-both.entry_py).abs()<0.05) & ((both.sl_pine-both.sl_py).abs()<0.15) & (both.res_pine==both.res_py)]
print('fully identical (dir, entry, sl, result)', len(ok))
for _, r in m.sort_values('k').iterrows():
    if r._merge!='both' or r.retning!=r.dir or abs(r.entry_pine-r.entry_py)>0.05 or r.res_pine!=r.res_py:
        print(r.k, r._merge, r.retning, r.get('dir'), r.entry_pine, r.entry_py, r.res_pine, r.res_py)
