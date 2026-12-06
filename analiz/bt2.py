import pandas as pd, numpy as np, sys
exec(open('bt.py').read().split("COSTS=")[0])
C=d.close
SIG={'SMA50 trend':sma_trend(C,50),'SMA100 trend':sma_trend(C,100),'SMA200 trend':sma_trend(C,200),
     'SMA20/100 kesisim':sma_cross(C,20,100),'Donchian 20/10':donchian(C,20,10),'Donchian 55/20':donchian(C,55,20)}
COSTS={'0.15%':0.0015,'0.55%':0.0055,'0.95%':0.0095}
def run(start,end):
    c=C[start:end]; rows=[]
    for cn,cost in COSTS.items():
        rows.append(dict(strat='Al-tut',fee=cn,trades=1,**stats((c/c.iloc[0])*(1-cost))))
        for n,s in SIG.items():
            e,t=pos_backtest(c,s[start:end],cost); rows.append(dict(strat=n,fee=cn,trades=t,**stats(e)))
        for sp in (0.01,0.02,0.04):
            e=grid(h.close[start:end],sp,10,cost*0.6)  # grid uses limit (maker) orders
            rows.append(dict(strat=f'Grid %{int(sp*100)}',fee=cn,trades=-1,**stats(e.resample('1D').last())))
        v,inv=dca(c,cost); rows.append(dict(strat='Haftalik DCA',fee=cn,trades=len(c.resample('W').last()),total=v/inv-1,cagr=np.nan,maxdd=np.nan,sharpe=np.nan))
    return pd.DataFrame(rows)
pd.set_option('display.width',200); pd.set_option('display.float_format',lambda x:f'{x:.2f}')
for a,b in [('2018-01-01','2026-12-05'),('2018-01-01','2022-12-31'),('2023-01-01','2026-12-05'),('2025-01-01','2026-12-05'),('2026-01-01','2026-12-05')]:
    df=run(a,b); df.to_csv(f'res_{a[:4]}_{b[:4]}.csv',index=False)
    print('=====',a,b); print(df[df.fee=='0.55%'].to_string(index=False)); sys.stdout.flush()
