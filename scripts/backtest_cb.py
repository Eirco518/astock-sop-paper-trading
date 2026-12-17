"""CB double-low backtest. Data: Eastmoney per-bond history (close/premium)
fetched by fetch_cb_history.py + universe metadata (rating/expire = current
snapshot, lookahead caveat). Rules adapted from public g3-style parameters
(price 95-120, premium<=30%, rating>=AA-, non-ST, >90d to expiry, top N
double-low, sell when out of top 2N or price>135). Account 20,000 CNY,
lot=10, commission 0.025% min 5 both sides, slippage 0.1% adverse."""
import json,os,random,statistics,sys
from collections import defaultdict
BASE=os.environ.get('CB_DATA_DIR',os.path.dirname(os.path.abspath(__file__)))
hist=json.load(open(f'{BASE}/cb_history.json'))['bonds']
raw=json.load(open(f'{BASE}/cb_raw.json'))
meta={}
for r in raw:
    meta[r['SECURITY_CODE']]={'name':r['SECURITY_NAME_ABBR'],'stock_name':r.get('SECURITY_SHORT_NAME') or '',
      'rating':r.get('RATING') or '','expire':(r.get('EXPIRE_DATE') or '')[:10],
      'listing':(r.get('LISTING_DATE') or '')[:10],'delist':(r.get('DELIST_DATE') or '')[:10]}
GOOD_RATING={'AAA','AA+','AA','AA-','AA+sti','AAsti','AA-sti'}
# date -> {code:(close,premium)}
by_date=defaultdict(dict)
for code,rows in hist.items():
    for d,close,prem,sv,pbv in rows:
        if close and prem is not None and d>='2020-01-01':
            by_date[d][code]=(float(close),float(prem))
dates=sorted(by_date)
print('history bonds',len(hist),'dates',len(dates),dates[0] if dates else None,dates[-1] if dates else None)

def eligible(d,code,price,prem):
    m=meta.get(code)
    if not m: return False
    if not (95<=price<=120): return False
    if prem>30: return False
    if m['rating'] not in GOOD_RATING: return False
    if 'ST' in m['stock_name']: return False
    if m['expire'] and (m['expire']<=d): return False
    # >90 days to expiry approx
    if m['expire']:
        from datetime import date
        y1,m1,d1=map(int,d.split('-')); y2,m2,d2=map(int,m['expire'].split('-'))
        if (date(y2,m2,d2)-date(y1,m1,d1)).days<90: return False
    return True

def run(topn=10,rebal='weekly',seed=None,start='2021-01-01',cost_mult=1.0):
    rng=random.Random(seed) if seed is not None else None
    cash=20000.0; pos={}; last_price={}  # code -> qty(zhang)
    curve=[]; trades=0; wins=0; closed=0; fees=0.0
    last_key=None
    for i,d in enumerate(dates):
        if d<start: continue
        px=by_date[d]
        for c,(pr,_) in px.items(): last_price[c]=pr
        nav=cash+sum(q*last_price.get(c,0) for c,q in pos.items())
        # bonds missing price (delisted): liquidate at last known handled below
        curve.append((d,nav))
        key=d[:7] if rebal=='monthly' else d[:4]+'-'+str((int(d[5:7])-1)*5+ (int(d[8:10])-1)//7)
        # weekly: rebalance on first trading day of ISO week approx via weekday change
        from datetime import date
        y,m,dd=map(int,d.split('-')); iso=date(y,m,dd).isocalendar()
        key=f'{iso[0]}-{iso[1]}' if rebal=='weekly' else d[:7]
        if key==last_key: continue
        last_key=key
        cand=[]
        for c,(price,prem) in px.items():
            if eligible(d,c,price,prem):
                cand.append((price+prem,c,price,prem))
        cand.sort()
        ranked=[c for _,c,_,_ in cand]
        if rng is not None:
            shuffled=ranked[:]; rng.shuffle(shuffled)
            picks=shuffled[:topn]; keep=set(shuffled[:topn*2])
        else:
            picks=ranked[:topn]; keep=set(ranked[:topn*2])
        # sell: not in keep, or price>135, or no price
        for c in list(pos):
            price=px.get(c,(None,None))[0]
            if price is None:
                # delisted/no data: liquidate at last known close (forced
                # redemption/conversion approx; caveat in report)
                price=last_price.get(c,100)
                amt=pos[c]*price; cash+=amt; del pos[c]; closed+=1; trades+=1; continue
            if c not in keep or price>135:
                amt=pos[c]*price*(1-0.001); fee=max(amt*0.00025,5)*cost_mult
                cash+=amt-fee; fees+=fee; trades+=1; closed+=1; del pos[c]
        # buy picks not held, equal budget
        nav=cash+sum(q*px[c][0] for c,q in pos.items() if c in px)
        budget=nav/topn
        for c in picks:
            if c in pos or len(pos)>=topn: continue
            price=px[c][0]*(1+0.001)
            qty=int(budget//(price*10))*10
            if qty<10: continue
            amt=qty*price; fee=max(amt*0.00025,5)*cost_mult
            if amt+fee>cash: continue
            cash-=amt+fee; fees+=fee; pos[c]=qty; trades+=1
    if not curve: return None
    vals=[v for _,v in curve]
    peak=vals[0]; mdd=0
    for v in vals:
        peak=max(peak,v); mdd=min(mdd,v/peak-1)
    years=(len(vals)/244)
    total=vals[-1]/20000-1
    ann=(vals[-1]/20000)**(1/years)-1 if years>0 else 0
    # weekly win rate
    wk=[vals[i]/vals[i-5]-1 for i in range(5,len(vals),5)]
    return {'start':curve[0][0],'end':curve[-1][0],'final':round(vals[-1],2),
      'total_pct':round(total*100,2),'ann_pct':round(ann*100,2),'mdd_pct':round(mdd*100,2),
      'trades':trades,'fees':round(fees,2),'week_win_pct':round(sum(1 for x in wk if x>0)/len(wk)*100,1) if wk else None,
      'holdings_end':len(pos)}

def bench_ew(start='2021-01-01'):
    # equal-weight all bonds priced 80-200, monthly rebalance, no costs (index-like)
    cash=20000.0; pos={}; curve=[]; last=None; last_price={}
    for d in dates:
        if d<start: continue
        px=by_date[d]
        for c,(pr,_) in px.items(): last_price[c]=pr
        nav=cash+sum(q*last_price.get(c,0) for c,q in pos.items())
        curve.append((d,nav))
        if d[:7]==last: continue
        last=d[:7]
        cand=[c for c,(p,pr) in px.items() if 80<=p<=200]
        if not cand: continue
        # liquidate all at close, rebuy equal (fractional, no cost)
        cash=nav; pos={}
        budget=cash/len(cand)
        for c in cand: pos[c]=budget/px[c][0]
        cash=0
    vals=[v for _,v in curve]; peak=vals[0]; mdd=0
    for v in vals: peak=max(peak,v); mdd=min(mdd,v/peak-1)
    years=len(vals)/244
    return {'final':round(vals[-1],2),'total_pct':round((vals[-1]/20000-1)*100,2),
      'ann_pct':round(((vals[-1]/20000)**(1/years)-1)*100,2),'mdd_pct':round(mdd*100,2)}

if __name__=='__main__':
    print('double-low top10 weekly ',run(10,'weekly'))
    print('double-low top10 monthly',run(10,'monthly'))
    print('double-low top15 weekly ',run(15,'weekly'))
    print('EW all-CB bench monthly ',bench_ew())
    rnd=[run(10,'weekly',seed=s) for s in range(20)]
    anns=sorted(r['ann_pct'] for r in rnd)
    print('random control ann% median',statistics.median(anns),'p10',anns[2],'p90',anns[-3])
    for yr in ('2021','2022','2023','2024','2025','2026'):
        print(yr,run(10,'weekly',start=f'{yr}-01-01'))
