import sys, importlib.util, pandas as pd, numpy as np
spec = importlib.util.spec_from_file_location('E', '/mnt/project-files/backtest/smt4/engine.py'); E = importlib.util.module_from_spec(spec); spec.loader.exec_module(E)
E.BAR = 60
import x1r_port as port
nas = pd.read_pickle('NAS100.pkl').set_index('time'); spx = pd.read_pickle('US500.pkl').set_index('time')
idx = nas.index.intersection(spx.index); start = nas.index.values[-int(sys.argv[2])]
idx = idx[idx >= start]
N = nas.loc[idx]; S = spx.loc[idx]
ms = float(sys.argv[1])
p = dict(E.DEFAULTS, trendDef='px200', P=3, minStrength=ms, trendMode='Hide', gapMin=15)
sig = E.find_signals(N, S, p)
sig = [s for s in sig if s['aligned'] and not s['blocked'] and s['strength'] >= 60]
mine = port.run(nas.reset_index(), spx.reset_index(), start)[1]
a = {(s['t'], s['bull']) for s in sig}; b = {(s['t'], s['bull']) for s in mine}
print('engine.py minStrength', ms, ': signals', len(a), ' my port', len(b), ' common', len(a & b))
for x in sorted(a ^ b): print('  only', 'engine' if x in a else 'port', pd.Timestamp(x[0]+60, unit='s', tz='UTC').tz_convert('Europe/Oslo').strftime('%d.%m %H:%M'), 'BUY' if x[1] else 'SELL')
