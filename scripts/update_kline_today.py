"""Incremental KHunter stock_kline update via sidecar /kline_recent (light).
Serial, throttled. Inserts bars after MAX(date) up to today (run post-close only)."""
import sqlite3, time, datetime, requests
DB = "/app/data/stock_selection.db"
BASE = "http://astock-tdx:18889"
c = sqlite3.connect(DB, timeout=60)
c.execute("PRAGMA journal_mode=WAL")
maxd = c.execute("SELECT MAX(date) FROM stock_kline").fetchone()[0]
today = datetime.date.today().isoformat()
codes = [r[0] for r in c.execute("SELECT code FROM stock_basic ORDER BY code")]
print("start max_date", maxd, "today", today, "codes", len(codes), flush=True)
def full(code):
    if code.startswith("920"): return "bj"+code
    if code.startswith(("6","5","9")): return "sh"+code
    if code.startswith(("4","8")): return "bj"+code
    return "sz"+code
sess = requests.Session()
done = inserted = failed = 0
for code in codes:
    try:
        r = sess.get(BASE+"/kline_recent", params={"code": full(code), "count": 8}, timeout=20)
        r.raise_for_status()
        bars = r.json().get("bars", [])
        rows = [(code, b["date"], b["open"], b["high"], b["low"], b["close"],
                 int((b.get("volume") or 0)/100))
                for b in bars if b["close"] and maxd < b["date"] <= today]
        if rows:
            cur = c.executemany(
                "INSERT OR IGNORE INTO stock_kline (code,date,open,high,low,close,volume) VALUES (?,?,?,?,?,?,?)", rows)
            inserted += cur.rowcount if cur.rowcount > 0 else 0
        done += 1
    except Exception as e:
        failed += 1
        if failed <= 20: print("FAIL", code, e, flush=True)
    if done % 500 == 0 and done:
        c.commit()
        print("progress", done, "/", len(codes), "inserted", inserted, "failed", failed, flush=True)
    time.sleep(0.03)
c.commit()
print("DONE done", done, "inserted", inserted, "failed", failed, flush=True)
print("max_date", c.execute("SELECT MAX(date) FROM stock_kline").fetchone()[0],
      "rows", c.execute("SELECT COUNT(*) FROM stock_kline").fetchone()[0], flush=True)
print(c.execute("SELECT date,COUNT(*) FROM stock_kline WHERE date>? GROUP BY date", (maxd,)).fetchall(), flush=True)
