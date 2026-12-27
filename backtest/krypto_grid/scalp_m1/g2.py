import itertools
L=[]
for (sig,N),tn,(st,n,hd),tr,lock,hr,vx in itertools.product([(0,1),(1,15),(1,60),(1,240),(2,30),(2,120),(3,15)],(1,2,4,3,5),[(0,0,6),(0,0,16),(2,1,4),(4,1,8),(8,1,16),(3,2,9),(6,2,18),(8,2,24)],(1,3,10,30),(0,1),(0,2),(0,1.3)):
    if sig==0 and vx: continue
    nm=f"{sig}|{N}|{tn}|{st}|{n}|{hd}|{tr}|{lock}|{hr}|{vx}";L.append(f"{nm} {sig} {N} {tn} {st} {n} {hd} {tr} {lock} 2880 {hr} {vx} 0 0")
open('f1/grid2','w').write('\n'.join(L));print(len(L))
