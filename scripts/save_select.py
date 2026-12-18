import requests, json, datetime
data=json.load(open('/app/data/select_result.json'))
today=datetime.date.today().isoformat()
r=requests.post('http://127.0.0.1:5001/api/save_selection',json={
 'results':data['data'],'time':datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
 'end_date':today},timeout=300)
print(r.status_code, r.text[:500])
