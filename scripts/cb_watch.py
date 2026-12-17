"""CB shadow watchlist (observation only, no orders). Reads cb_universe.json
snapshot; refresh via fetch+build scripts post-close. g3-style eligibility:
price 95-120, premium<=30%, rating>=AA-, non-ST stock, >90d to expiry."""
import json,os
from datetime import date
BASE=os.path.dirname(os.path.abspath(__file__))
d=json.load(open(f'{BASE}/cb_universe.json'))
GOOD={'AAA','AA+','AA','AA-','AA+sti','AAsti','AA-sti'}
today=date.today()
rows=[]
for b in d['bonds']:
    if not b['bond_price'] or b['premium_pct'] is None: continue
    flags=[]
    if not (95<=b['bond_price']<=120): flags.append('价不在95-120')
    if b['premium_pct']>30: flags.append('溢价>30%')
    if b['rating'] not in GOOD: flags.append(f"评级{b['rating']}")
    if 'ST' in (b['stock_name'] or ''): flags.append('正股ST')
    if b['expire_date']:
        y,m,dd=map(int,b['expire_date'].split('-'))
        if (date(y,m,dd)-today).days<90: flags.append('距到期<90天')
    if b['stock_price'] and b['redeem_trigger_price'] and b['stock_price']>=b['redeem_trigger_price']*0.95:
        flags.append('正股价接近强赎触发价')
    rows.append((b['double_low'],b,flags))
rows.sort(key=lambda x:x[0] if x[0] is not None else 9999)
print(f"转债影子观察名单（清单更新 {d['updated_at']}，在市 {d['count']} 只；只观察不下单）")
print('双低合格前10:')
n=0
for dl,b,flags in rows:
    if flags: continue
    print(f" {b['code']} {b['name']} 价{b['bond_price']} 溢价{b['premium_pct']}% 双低{dl} 评级{b['rating']} 到期{b['expire_date']} 正股{b['stock_name']}")
    n+=1
    if n>=10: break
print('双低最低但不合格（看风险标记）:')
n=0
for dl,b,flags in rows:
    if not flags: continue
    print(f" {b['code']} {b['name']} 价{b['bond_price']} 溢价{b['premium_pct']}% 双低{dl} 评级{b['rating']} 标记:{','.join(flags)}")
    n+=1
    if n>=5: break
