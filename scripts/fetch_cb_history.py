"""Fetch per-bond historical premium (Eastmoney datacenter RPTA_WEB_KZZ_LS,
interface definition referenced from AKShare MIT bond_cb_value_analysis_em).
Throttle: >=2.6s + jitter; stop immediately on 403/429/disconnect. Resumable."""
import json,os,random,sys,time,urllib.request,urllib.parse
OUT=os.environ.get('CB_HISTORY',os.path.join(os.path.dirname(os.path.abspath(__file__)),'cb_history.json'))
codes=json.load(open(os.environ.get('CB_ORDER',os.path.join(os.path.dirname(os.path.abspath(__file__)),'cb_order.json'))))
data={}
if os.path.exists(OUT):
    data=json.load(open(OUT)).get('bonds',{})
print('resume have',len(data),'of',len(codes),flush=True)
for i,code in enumerate(codes):
    if code in data: continue
    p={'sty':'ALL','token':'894050c76af8597a853f5b408b759f5d','st':'date','sr':'1',
       'source':'WEB','type':'RPTA_WEB_KZZ_LS','filter':f'(zcode="{code}")','p':'1','ps':'8000'}
    url='https://datacenter-web.eastmoney.com/api/data/get?'+urllib.parse.urlencode(p)
    req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
    try:
        with urllib.request.urlopen(req,timeout=30) as r:
            d=json.load(r)
    except Exception as e:
        print('STOP',code,e,flush=True)
        json.dump({'bonds':data,'stopped_at':code,'error':str(e)},open(OUT,'w'))
        sys.exit(1)
    rows=((d.get('result') or {}).get('data')) or []
    data[code]=[[r.get('DATE','')[:10],r.get('FCLOSE'),r.get('SWAPOR'),r.get('SWAPVALUE'),r.get('PUREBONDVALUE')] for r in rows]
    if i%50==0:
        print(i,code,'rows',len(rows),'have',len(data),flush=True)
        json.dump({'bonds':data},open(OUT,'w'))
    time.sleep(2.6+random.uniform(0,0.8))
json.dump({'fetched_at':time.strftime('%Y-%m-%d %H:%M:%S'),'bonds':data},open(OUT,'w'))
print('DONE',len(data))
