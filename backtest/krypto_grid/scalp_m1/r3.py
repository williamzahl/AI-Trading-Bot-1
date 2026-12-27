import sys;sys.path.insert(0,'f1')
from wk import *
A=[L(1,60,1,4,1,8,3),L(1,30,1,4,1,8,3),L(1,60,1,0,0,9,30),L(1,60,1,3,1,9,30)]
run([(l,c) for l in A for c in('0 0','1 0.5','1.5 0.5','2.5 1')])
