import itertools
L=[]
for sig,Ns,ks in((0,(5,15,30,60,120,240),(0,3)),(1,(15,60,240),(0,3)),(2,(5,15,60),(2,3.5)),(3,(5,15,60),(2,3.5))):
  for N,k,st,tr,hr,tn,vx,py in itertools.product(Ns,ks,(2,4,8,16),(1,3),(0,1),(0,1,3),(0,1.5),(0,2)):
    if tn==0 and hr==1 and False:continue
    nm=f"{'brudd fade mom rev'.split()[sig]}|{N}|{k}|{st}|{tr}|{hr}|{tn}|{vx}|{py}"
    L.append(f"{nm} {sig} {N} {k} {st} {tr} 1440 {hr} {tn} {vx} {py}")
open('f1/grid','w').write('\n'.join(L));print(len(L))
