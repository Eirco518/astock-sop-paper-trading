"""Fill KHunter sector_fund_flow / industry_fund_flow from local K-line + sector mapping.

No real sector net-inflow source locally (sector fund flow tables were empty).
Proxy caliber, explicitly labeled period='amount_proxy_1d':
  main_net_flow  = sector total turnover amount that day (CNY, amount proxy, NOT net inflow)
  net_flow_rate  = median member change_pct that day
  super/large/medium/small net flow = NULL (no data, not fabricated)
Also refreshes stock_sector.sector_change / rank_position.
Run post-close after K-line update. Idempotent per flow_date+period.
"""
import sqlite3, statistics, datetime, sys
DB = "/app/data/stock_selection.db"
c = sqlite3.connect(DB, timeout=60)
c.row_factory = sqlite3.Row
dates = [r[0] for r in c.execute(
    "SELECT DISTINCT date FROM stock_kline ORDER BY date DESC LIMIT 2")]
if len(dates) < 2:
    print("not enough kline dates", dates); sys.exit(1)
d1, d0 = dates[0], dates[1]
print("flow_date", d1, "prev", d0, flush=True)
chg, amt = {}, {}
prev = {r["code"]: r["close"] for r in c.execute(
    "SELECT code,close FROM stock_kline WHERE date=?", (d0,))}
for r in c.execute("SELECT code,close,volume FROM stock_kline WHERE date=?", (d1,)):
    p = prev.get(r["code"])
    if p and r["close"]:
        chg[r["code"]] = (r["close"]/p - 1) * 100
        amt[r["code"]] = (r["volume"] or 0) * 100 * r["close"]  # volume in lots
print("stocks with change", len(chg), flush=True)
sectors = c.execute(
    "SELECT sector_code,sector_name,sector_type FROM stock_sector").fetchall()
members = {}
for r in c.execute("SELECT stock_code,sector_code FROM stock_sector_mapping"):
    members.setdefault(r["sector_code"], []).append(r["stock_code"])
now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
rows_sector, rows_industry, updates = [], [], []
for s in sectors:
    codes = [x for x in members.get(s["sector_code"], []) if x in chg]
    if len(codes) < 3:
        continue
    med = statistics.median(chg[x] for x in codes)
    total_amt = sum(amt[x] for x in codes)
    row = (s["sector_code"], s["sector_name"], d1, "amount_proxy_1d",
           total_amt, None, None, None, None, med, now)
    (rows_industry if s["sector_type"] == "I" else rows_sector).append(row)
    updates.append((med, s["sector_code"]))
for table, rows, code_col, name_col in [
        ("sector_fund_flow", rows_sector, "sector_code", "sector_name"),
        ("industry_fund_flow", rows_industry, "industry_code", "industry_name")]:
    c.execute(f"DELETE FROM {table} WHERE flow_date=? AND period='amount_proxy_1d'", (d1,))
    c.executemany(
        f"INSERT INTO {table} ({code_col},{name_col},flow_date,period,main_net_flow,"
        "super_large_net_flow,large_net_flow,medium_net_flow,small_net_flow,"
        "net_flow_rate,created_date) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    print(table, len(rows), flush=True)
updates.sort(reverse=True)
for rank, (med, code) in enumerate(updates, 1):
    c.execute("UPDATE stock_sector SET sector_change=?,rank_position=?,updated_date=? "
              "WHERE sector_code=?", (med, rank, now, code))
c.commit()
top = c.execute("SELECT sector_name,net_flow_rate,main_net_flow FROM sector_fund_flow "
                "WHERE flow_date=? ORDER BY net_flow_rate DESC LIMIT 5", (d1,)).fetchall()
print("top sectors", [tuple(r) for r in top], flush=True)
topi = c.execute("SELECT industry_name,net_flow_rate FROM industry_fund_flow "
                 "WHERE flow_date=? ORDER BY net_flow_rate DESC LIMIT 5", (d1,)).fetchall()
print("top industries", [tuple(r) for r in topi], flush=True)
print("DONE", flush=True)
