"""Score selection hits + watchlist, backfill selection_record industry/sector/score/rank.

Event dimension: reduce-plan realtime cninfo fetch replaced by local
stock_announcement lookup (118-stock coverage; uncovered = no hit, same
degradation as fetch failure, but fast and no external hammering).
"""
import sqlite3, time, datetime, logging, requests, json
logging.disable(logging.WARNING)
DB = "/app/data/stock_selection.db"
today = datetime.date.today().isoformat()
c = sqlite3.connect(DB, timeout=60); c.row_factory = sqlite3.Row

# --- backfill industry/sector from mapping (smallest member-count sector per type)
junk = ('昨日','昨曾','社保','承诺','通达信','融资融券','沪股通','深股通','MSCI','标普','富时',
        '证金','汇金','养老','QFII','预盈','预亏','增持','减持','回购','破净','低价','高价','次新','连板','涨停','断板')
sec = {r['sector_code']: r for r in c.execute("SELECT * FROM stock_sector")}
best = {}
for r in c.execute("SELECT stock_code,sector_code FROM stock_sector_mapping"):
    s = sec.get(r['sector_code'])
    if not s or any(j in s['sector_name'] for j in junk):
        continue
    key = (r['stock_code'], s['sector_type'])
    if key not in best or (s['stock_count'] or 9999) < (best[key]['stock_count'] or 9999):
        best[key] = s
rows = c.execute("SELECT id,stock_code FROM stock_selection_record WHERE selection_date=?",
                 (today,)).fetchall()
for r in rows:
    ind = best.get((r['stock_code'], 'I'))
    con = best.get((r['stock_code'], 'N'))
    c.execute("UPDATE stock_selection_record SET industry=?,sector=? WHERE id=?",
              (ind['sector_name'] if ind else None,
               con['sector_name'] if con else None, r['id']))
    if ind:
        c.execute("UPDATE stock_basic SET industry=? WHERE code=? AND (industry IS NULL OR industry='')",
                  (ind['sector_name'], r['stock_code']))
c.commit()
print('selection rows backfilled', len(rows), flush=True)

# --- codes to score: selection hits + panel watchlist
codes = [r['stock_code'] for r in c.execute(
    "SELECT stock_code FROM stock_selection_record WHERE selection_date=? "
    "ORDER BY strategy_count DESC", (today,))]
try:
    wl = requests.get('http://astock-paper:18888/api/watchlist', timeout=15).json()
    watch = [i['code'] for i in wl.get('items', []) if len(i['code']) == 6]
except Exception as e:
    watch = []; print('watchlist fetch fail', e, flush=True)
for w in watch:
    if w not in codes:
        codes.append(w)
print('to score', len(codes), 'watchlist', len(watch), flush=True)

# --- local reduce-plan lookup instead of cninfo realtime
from trading import reduce_plan_cache as rpc
ann = {}
for r in c.execute("SELECT stock_code,ann_date,title FROM stock_announcement"):
    if rpc.is_reduce_plan_title(r['title']):
        ann.setdefault(r['stock_code'], []).append(
            {'title': r['title'], 'ann_date': r['ann_date'].replace('-', '')})
rpc.fetch_reduce_plans = lambda code, score_date=None: ann.get(code, [])
print('reduce-plan local coverage codes', len(ann), flush=True)

from utils.global_db import get_global_db
from trading.stock_score_calculator import StockScoreCalculator
from trading.stock_score_dao import StockScoreDAO
calc = StockScoreCalculator(db_manager=get_global_db())
dao = StockScoreDAO()
t0 = time.time(); ok = fail = 0; results = {}
for i, code in enumerate(codes, 1):
    print('scoring', i, code, flush=True)
    try:
        s = calc.calculate_score(code, today)
        dao.save_score(s)
        results[code] = s.total_score
        ok += 1
    except Exception as e:
        fail += 1
        if fail <= 10: print('FAIL', code, e, flush=True)
    if i % 50 == 0:
        print('progress', i, '/', len(codes), 'ok', ok, 'elapsed', round(time.time()-t0), flush=True)
print('scored ok', ok, 'fail', fail, 'elapsed', round(time.time()-t0), flush=True)

# --- write score/rank back to selection_record
sel = [r['stock_code'] for r in c.execute(
    "SELECT stock_code FROM stock_selection_record WHERE selection_date=?", (today,))]
ranked = sorted([x for x in sel if x in results], key=lambda x: -results[x])
for rank, code in enumerate(ranked, 1):
    c.execute("UPDATE stock_selection_record SET score=?,rank_position=? "
              "WHERE selection_date=? AND stock_code=?",
              (results[code], rank, today, code))
c.commit()
print('ranked', len(ranked), 'top5', [(x, results[x]) for x in ranked[:5]], flush=True)
print('score coverage today', c.execute(
    "SELECT COUNT(*) FROM stock_score WHERE score_date=?", (today,)).fetchone()[0], flush=True)
print('tech nonzero', c.execute(
    "SELECT COUNT(*) FROM stock_score WHERE score_date=? AND technical_score<>0",
    (today,)).fetchone()[0], flush=True)
print('DONE', flush=True)
