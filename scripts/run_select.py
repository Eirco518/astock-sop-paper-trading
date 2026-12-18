import requests, json, time, datetime
today = datetime.date.today().isoformat()
t0=time.time()
r = requests.post('http://127.0.0.1:5001/api/select',
                  json={'end_date': today, 'logic': 'or'}, timeout=1800)
print('status', r.status_code, 'elapsed', round(time.time()-t0,1))
data = r.json()
with open('/app/data/select_result.json','w') as f: json.dump(data,f,ensure_ascii=False)
print('success', data.get('success'), 'keys', list(data.keys()))
d = data.get('data') or {}
if isinstance(d, dict):
    for k,v in d.items():
        print(k, len(v) if isinstance(v,(list,dict)) else v)
print(str(data)[:500])
