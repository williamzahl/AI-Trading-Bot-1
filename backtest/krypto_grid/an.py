import pandas as pd,sys
c='sym tag typ step n slx tp trend dir rounds win stops orders is oos dd ddo'.split()+[f'y{y}' for y in range(2020,2027)]
d=pd.read_csv('lab.csv',names=c); d['net']=d['is']+d.oos
d.loc[(d.sym=='BTC')&(d.tag=='noswap'),'tag']='free'
pd.set_option('display.width',220,'display.max_columns',40,'display.max_rows',200)
g=d.groupby(['tag','sym','typ','dir','trend'])
t=g.agg(med=('net','median'),best=('net','max'),pos=('net',lambda x:(x>0).mean()),dd=('dd','median'),win=('win','median')).round(2)
t['both']=g.apply(lambda x:((x['is']>0)&(x.oos>0)).mean()).round(2)
print(t.to_string())
