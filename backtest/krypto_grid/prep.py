import numpy as np,pandas as pd,glob,os
os.makedirs('bin',exist_ok=True)
def save(n,a): a.astype('<f8').tofile(f'bin/{n}.bin'); print(n,len(a),pd.to_datetime(a[0,0],unit='s'),pd.to_datetime(a[-1,0],unit='s'))
for f in sorted(glob.glob('k1m/*.npy')):
    a=np.load(f)[:,:5]; a=a[(a[:,1:]>0).all(1)]; a=a[np.argsort(a[:,0])]; save(os.path.basename(f)[:-8],a)
for s in('NAS100','US500'):
    d=pd.read_csv(f'/mnt/project-files/backtest/data/PEPPER_{s}_1m.csv.gz')
    print(s,d.spread.describe()[['mean','50%']].tolist(),d.close.iloc[-1])
    save(s,d[['time','open','high','low','close']].values)
