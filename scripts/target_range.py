#!/usr/bin/env python3
"""个股目标区间估算（影子模块，不下单）。
方法来源：Wilder ATR(1978) 波动带、swing 高低点支撑压力、量价状态分类。
输入代码，输出压力/支撑、ATR、目标涨幅区间、止盈/止损建议价。"""
import json, os, subprocess, sys

SSH_CONFIG = os.environ.get("PAPER_SSH_CONFIG", os.path.expanduser("~/.ssh/config"))
SSH_HOST = os.environ.get("PAPER_SSH_HOST", "istoreos-vm")

def fetch_kline(code, days=90):
    py = ("from app import main;import json;"
          f"print(json.dumps(main.get_kline('{code}',days={days})['bars']))")
    out = subprocess.run(["ssh","-F",SSH_CONFIG,"-o","ConnectTimeout=15",SSH_HOST,
                          f'docker exec astock-paper python3 -c "{py}"'],
                         capture_output=True, text=True, timeout=90)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[:300])
    return json.loads(out.stdout)

def atr14(bars):
    trs=[]
    for i in range(1,len(bars)):
        h,l,pc=bars[i]["high"],bars[i]["low"],bars[i-1]["close"]
        trs.append(max(h-l,abs(h-pc),abs(l-pc)))
    if len(trs)<14: return sum(trs)/len(trs)
    a=sum(trs[:14])/14
    for tr in trs[14:]: a=(a*13+tr)/14
    return a

def swings(bars, win=3):
    highs=[]; lows=[]
    for i in range(win,len(bars)-win):
        seg=bars[i-win:i+win+1]
        if bars[i]["high"]==max(b["high"] for b in seg): highs.append(bars[i]["high"])
        if bars[i]["low"]==min(b["low"] for b in seg): lows.append(bars[i]["low"])
    return highs,lows

def analyze(code, bars):
    bars=[b for b in bars if b.get("close")]
    last=bars[-1]; close=last["close"]
    atr=atr14(bars); atr_pct=atr/close*100
    ma=lambda n: sum(b["close"] for b in bars[-n:])/n
    ma5,ma20,ma60=ma(5),ma(20),ma(60)
    highs,lows=swings(bars[-60:])
    res=sorted([h for h in highs if h>close*1.005])
    sup=sorted([l for l in lows if l<close*0.995],reverse=True)
    resistance=min(res[0], max(b["high"] for b in bars[-20:])) if res else max(b["high"] for b in bars[-20:])
    recent_high=max(b["high"] for b in bars[-6:-1])
    if close*1.005<recent_high<resistance: resistance=recent_high
    support=max(sup[0] if sup else 0, ma20 if ma20<close else 0, min(b["low"] for b in bars[-10:]))
    vol5=sum(b["volume"] for b in bars[-6:-1])/5
    vr=last["volume"]/vol5 if vol5 else 0
    chg=(close/bars[-2]["close"]-1)*100
    upper=(last["high"]-max(last["open"],close))/close*100
    # 量价状态
    if vr>=1.5 and chg>=2: state="放量上涨（进攻）"
    elif vr>=1.5 and abs(chg)<1: state="放量滞涨（压力位分歧/派发警惕）"
    elif vr>=1.5 and chg<=-2: state="放量下跌（出货/恐慌）"
    elif vr<0.7 and chg>0: state="缩量上涨（跟风不足）"
    elif vr<0.7 and chg<0: state="缩量下跌（抛压衰竭）"
    else: state="量价温和"
    if upper>=2: state+=f"，长上影{upper:.1f}%上方抛压"
    # 目标区间：0.8~1.5 ATR 与压力位取低，短线封顶+6%（涨停例外不在此列）
    t_lo=min(close+0.8*atr, resistance)
    t_hi=min(close+1.5*atr, max(resistance, close*1.02), close*1.06)
    if t_hi<t_lo: t_hi=t_lo
    stop=max(ma5*0.99, close-1.0*atr, close*0.95)
    return dict(code=code,date=last["date"],close=close,chg=chg,atr=atr,atr_pct=atr_pct,
                ma5=ma5,ma20=ma20,ma60=ma60,resistance=resistance,support=support,
                vol_ratio=vr,state=state,t_lo=t_lo,t_hi=t_hi,stop=stop)

def fmt(r):
    pct=lambda p:(p/r["close"]-1)*100
    return (f"{r['code']} {r['date']} 收{r['close']:.2f}({r['chg']:+.2f}%) "
            f"ATR{r['atr']:.2f}({r['atr_pct']:.1f}%/日) 量比{r['vol_ratio']:.2f}\n"
            f"  MA5 {r['ma5']:.2f} MA20 {r['ma20']:.2f} MA60 {r['ma60']:.2f} | "
            f"压力{r['resistance']:.2f}({pct(r['resistance']):+.1f}%) 支撑{r['support']:.2f}({pct(r['support']):+.1f}%)\n"
            f"  量价：{r['state']}\n"
            f"  目标区间 {r['t_lo']:.2f}~{r['t_hi']:.2f}（{pct(r['t_lo']):+.1f}%~{pct(r['t_hi']):+.1f}%）"
            f"止盈参考{r['t_lo']:.2f}起分段 | 止损参考{r['stop']:.2f}({pct(r['stop']):+.1f}%)")

if __name__=="__main__":
    codes=sys.argv[1:] or ["603662","000823"]
    for c in codes:
        try: print(fmt(analyze(c,fetch_kline(c))))
        except Exception as e: print(c,"失败:",e)
