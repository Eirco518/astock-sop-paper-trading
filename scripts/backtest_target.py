#!/usr/bin/env python3
"""目标区间止盈回测：在 khunter 容器内运行（只读DB）。
信号：MA5>MA20、收>MA20、量比>=1.2、当日涨0~5%、价3~60。次日开盘买入。
退出对比：A目标区间(压力/0.8-1.5ATR封顶6%) B固定+5% C固定+10%；共同止损-5%/收破MA5/最长5日。费用往返0.21%(佣金+印花+滑点近似)。"""
import sqlite3, statistics, collections
c=sqlite3.connect("file:/app/data/stock_selection.db?mode=ro",uri=True)
codes=[r[0] for r in c.execute("select code from stock_kline group by code having count(*)>=400")]
print("stocks",len(codes))
FEE=0.0021
res=collections.defaultdict(list); holds=collections.defaultdict(list); hits=0; sig=0
for code in codes:
    bars=c.execute("select date,open,high,low,close,volume from stock_kline where code=? order by date",(code,)).fetchall()
    closes=[b[4] for b in bars]
    # ATR Wilder rolling
    atr=[None]*len(bars); a=None
    for i in range(1,len(bars)):
        tr=max(bars[i][2]-bars[i][3],abs(bars[i][2]-closes[i-1]),abs(bars[i][3]-closes[i-1]))
        a=tr if a is None else (a*13+tr)/14; atr[i]=a
    i=60
    while i < len(bars)-6:
        ma5=sum(closes[i-4:i+1])/5; ma20=sum(closes[i-19:i+1])/20
        vol5=sum(b[5] for b in bars[i-5:i])/5
        chg=closes[i]/closes[i-1]-1
        if not (ma5>ma20 and closes[i]>ma20 and vol5 and bars[i][5]/vol5>=1.2 and 0<=chg<=0.05 and 3<=closes[i]<=60):
            i+=1; continue
        sig+=1
        entry=bars[i+1][1]
        if entry<=0: i+=1; continue
        recent_high=max(b[2] for b in bars[i-5:i])
        resistance=recent_high if recent_high>closes[i]*1.005 else max(b[2] for b in bars[i-19:i])
        t_lo=min(closes[i]+0.8*atr[i],resistance); t_hi=min(closes[i]+1.5*atr[i],max(resistance,closes[i]*1.02),closes[i]*1.06)
        targets={"A_target":max(t_lo,entry*1.01),"B_fix5":entry*1.05,"C_fix10":entry*1.10}
        if max(b[2] for b in bars[i+1:i+6])>=targets["A_target"]: hits+=1
        for name,tgt in targets.items():
            ret=None; hold=5
            for d in range(1,6):
                b=bars[i+d]; ma5d=sum(closes[i+d-4:i+d+1])/5
                if b[3]<=entry*0.95: ret=-0.05; hold=d; break
                if b[2]>=tgt: ret=tgt/entry-1; hold=d; break
                if d==5 or (d>=2 and b[4]<ma5d): ret=b[4]/entry-1; hold=d; break
            res[name].append(ret-FEE); holds[name].append(hold)
        i+=6  # 同股信号间隔，避免重叠
print("signals",sig,"target_hit_rate",round(hits/sig*100,1) if sig else 0)
for name in res:
    r=res[name]
    print(name,"n",len(r),"avg%",round(statistics.mean(r)*100,3),"win%",round(sum(1 for x in r if x>0)/len(r)*100,1),
          "median%",round(statistics.median(r)*100,3),"avg_hold",round(statistics.mean(holds[name]),2),
          "p10%",round(sorted(r)[len(r)//10]*100,2))
