src=open('mc.py').read().split('rows=[]')[0];exec(src)
import os
from multiprocessing import Pool
def f(k):
  o=[]
  g=[L(f'H{k}B'),L(f'H{k}E')]
  for nm,ds,w in(('B',g[:1],[1]),('B+E',g,[1,1])):
    a=mc(ds,w,5,14);b=mc(ds,w,10)
    o.append(f"{k} {nm:4} trial {a['best']}/{a['brudd']} fase1 {b['best']}/{b['brudd']} {b['dager']}d")
  return '\n'.join(o)
ks=[f'{n}{s}{r}' for n in(3,4,5) for s in(1,2) for r in('2','3','3.9') if os.path.exists(f'd_H{n}{s}{r}E.csv')]
print('\n'.join(Pool(4).map(f,ks)))
