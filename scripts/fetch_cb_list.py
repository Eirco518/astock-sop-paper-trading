import json,time,urllib.request,urllib.parse,sys,os
base='https://datacenter-web.eastmoney.com/api/data/v1/get?'
qc=('f2~01~CONVERT_STOCK_CODE~CONVERT_STOCK_PRICE,f235~10~SECURITY_CODE~TRANSFER_PRICE,'
'f236~10~SECURITY_CODE~TRANSFER_VALUE,f2~10~SECURITY_CODE~CURRENT_BOND_PRICE,'
'f237~10~SECURITY_CODE~TRANSFER_PREMIUM_RATIO,f239~10~SECURITY_CODE~RESALE_TRIG_PRICE,'
'f240~10~SECURITY_CODE~REDEEM_TRIG_PRICE,f23~01~CONVERT_STOCK_CODE~PBV_RATIO')
allrows=[]
for page in range(1,6):
    p={'reportName':'RPT_BOND_CB_LIST','columns':'ALL','quoteColumns':qc,'quoteType':'0','source':'WEB','client':'WEB','pageSize':'500','pageNumber':str(page),'sortColumns':'PUBLIC_START_DATE','sortTypes':'-1'}
    req=urllib.request.Request(base+urllib.parse.urlencode(p),headers={'User-Agent':'Mozilla/5.0'})
    try:
        with urllib.request.urlopen(req,timeout=30) as r: d=json.load(r)
    except Exception as e:
        print('STOP',page,e); sys.exit(1)
    rows=(d.get('result') or {}).get('data') or []
    print('page',page,len(rows)); allrows+=rows
    if len(rows)<500: break
    time.sleep(3)
out=os.path.join(os.path.dirname(os.path.abspath(__file__)),'cb_raw.json')
json.dump(allrows,open(out,'w'),ensure_ascii=False)
alive=[r['SECURITY_CODE'] for r in allrows if r.get('LISTING_DATE') and not r.get('DELIST_DATE')]
dead=sorted([r for r in allrows if r.get('LISTING_DATE') and r.get('DELIST_DATE')],key=lambda r:r['DELIST_DATE'],reverse=True)
json.dump(alive+[r['SECURITY_CODE'] for r in dead],open(os.path.join(os.path.dirname(out),'cb_order.json'),'w'))
print('total',len(allrows),'alive',len(alive))
