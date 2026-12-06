import pandas as pd, numpy as np
h=pd.read_csv('btc_1h.csv',index_col=0,parse_dates=True)
d=h.resample('1D').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()

def stats(eq):
    eq=eq.dropna(); r=eq.pct_change().dropna()
    yrs=(eq.index[-1]-eq.index[0]).days/365.25
    cagr=(eq.iloc[-1]/eq.iloc[0])**(1/yrs)-1
    dd=(eq/eq.cummax()-1).min()
    sh=r.mean()/r.std()*np.sqrt(365) if r.std()>0 else 0
    return dict(total=eq.iloc[-1]/eq.iloc[0]-1,cagr=cagr,maxdd=dd,sharpe=sh)

def pos_backtest(c,pos,cost):
    # pos decided at close t, applied from t+1 (no lookahead)
    p=pos.shift(1).fillna(0)
    r=c.pct_change().fillna(0)
    trades=p.diff().abs().fillna(0)
    eq=(1+p*r-trades*cost).cumprod()
    return eq, int((trades>0).sum())

def sma_trend(c,n): return (c>c.rolling(n).mean()).astype(float)
def sma_cross(c,f,s): return (c.rolling(f).mean()>c.rolling(s).mean()).astype(float)
def donchian(c,ent,ex):
    hi=c.rolling(ent).max().shift(1); lo=c.rolling(ex).min().shift(1)
    pos=np.zeros(len(c)); st=0
    for i,(x,a,b) in enumerate(zip(c.values,hi.values,lo.values)):
        if st==0 and not np.isnan(a) and x>a: st=1
        elif st==1 and not np.isnan(b) and x<b: st=0
        pos[i]=st
    return pd.Series(pos,index=c.index)

def grid(hc,spacing,levels,cost):
    # yearly reset static geometric grid centred at start price, maker limit orders, hourly closes
    out=[]; eq_all=[]
    cash0=1.0
    for y,g in hc.groupby(hc.index.year):
        p0=g.iloc[0]
        lv=p0*(1+spacing)**np.arange(-levels,levels+1)
        slot=cash0/(2*levels)  # capital per slot
        # start: slots above p0 hold coin (bought at p0), below in cash
        hold={i:(slot*(1-cost)/p0) for i in range(levels,2*levels)}  # slot i sells at lv[i+1]
        cash=cash0-slot*levels
        prev=p0; eq=[]
        for t,px in g.items():
            for i in range(2*levels):
                if i in hold and prev<lv[i+1]<=px:
                    cash+=hold.pop(i)*lv[i+1]*(1-cost)
                elif i not in hold and prev>lv[i]>=px and cash>=slot*0.999:
                    hold[i]=slot*(1-cost)/lv[i]; cash-=slot
            prev=px
            eq.append(cash+sum(hold.values())*px)
        e=pd.Series(eq,index=g.index)
        eq_all.append(e); cash0=e.iloc[-1]
    return pd.concat(eq_all)

def dca(c,cost,weekly=1.0):
    w=c.resample('W').last()
    coins=(weekly*(1-cost)/w).cumsum(); inv=np.arange(1,len(w)+1)*weekly
    return coins.iloc[-1]*c.iloc[-1], inv[-1]

COSTS={'dusuk(0.15%)':0.0015,'orta(0.55%)':0.0055,'yuksek(0.95%)':0.0095}
def run(start,end,label):
    c=d.close[start:end]; hc=h.close[start:end]
    rows=[]
    for cn,cost in COSTS.items():
        e=(c/c.iloc[0])*(1-cost); rows.append(dict(strat='Al-tut',cost=cn,trades=1,**stats(e)))
        for name,pos in [('SMA50',sma_trend(c,50)),('SMA100',sma_trend(c,100)),('SMA200',sma_trend(c,200)),
                         ('SMA20/100 kesisim',sma_cross(c,20,100)),('Donchian 20/10',donchian(c,20,10)),('Donchian 55/20',donchian(c,55,20))]:
            # warmup: use full data for indicators
            pass
        rows_tmp=[]
    return rows
