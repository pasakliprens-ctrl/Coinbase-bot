import pandas as pd
h=pd.read_csv('/tmp/dl/hist.csv.gz')
l=pd.read_csv('/tmp/dl/latest2.csv')
df=pd.concat([h,l]).drop_duplicates('timestamp').sort_values('timestamp')
df['ts']=pd.to_datetime(df.timestamp,unit='s',utc=True)
df=df.set_index('ts')
df=df[df.index>='2017-01-01']
o=df.resample('1h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
o.to_csv('/tmp/work/btc_1h.csv')
print(len(o), o.index[0], o.index[-1])
d=o.close.resample('1D').last()
print(d.resample('YE').last())
