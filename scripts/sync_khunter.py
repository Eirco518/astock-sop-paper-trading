"""Sync KHunter selection/score data to JSON for the paper panel.

Run inside the khunter container (read-only DB), JSON to stdout:
  docker exec -i khunter python3 - < sync_khunter.py > khunter.json
Honest empty state: no selection records -> selections=[] with counts.
"""
import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

DB = "file:/app/data/stock_selection.db?mode=ro"


def rows(conn, sql, args=()):
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute(sql, args)]


def main():
    conn = sqlite3.connect(DB, uri=True)
    sel_total = conn.execute(
        "SELECT COUNT(*) FROM stock_selection_record").fetchone()[0]
    selections = rows(conn, """
        SELECT strategy_name, stock_code AS code, stock_name AS name,
               industry, sector, selection_date, selection_price AS price,
               score, rank_position, strategy_count
        FROM stock_selection_record
        WHERE selection_date = (SELECT MAX(selection_date)
                                FROM stock_selection_record)
        ORDER BY rank_position, score DESC LIMIT 30""")
    score_total = conn.execute(
        "SELECT COUNT(*) FROM stock_score").fetchone()[0]
    scores = rows(conn, """
        SELECT stock_code AS code, stock_name AS name, score_date,
               technical_score, moneyflow_score, fundamental_score,
               sector_score, event_score, total_score, score_level,
               veto_flag, veto_reason
        FROM stock_score
        WHERE score_date = (SELECT MAX(score_date) FROM stock_score)
        ORDER BY total_score DESC LIMIT 30""")
    kline_max, kline_codes = conn.execute(
        "SELECT MAX(date), COUNT(DISTINCT code) FROM stock_kline").fetchone()
    basic_total = conn.execute(
        "SELECT COUNT(*) FROM stock_basic").fetchone()[0]
    temp = rows(conn, """
        SELECT trade_date, temperature, status, position_ratio, action
        FROM market_temperature ORDER BY trade_date DESC LIMIT 1""")
    risk = rows(conn, """
        SELECT date, risk_level, position_limit
        FROM risk_status ORDER BY date DESC LIMIT 1""")
    out = {
        "updated_at": datetime.now(ZoneInfo("Asia/Shanghai")).strftime(
            "%Y-%m-%d %H:%M:%S"),
        "source": "KHunter stock_selection.db (read-only sync)",
        "selection_total": sel_total,
        "selections": selections,
        "score_total": score_total,
        "scores": scores,
        "score_date": scores[0]["score_date"] if scores else None,
        "kline_max_date": kline_max,
        "kline_codes": kline_codes,
        "basic_total": basic_total,
        "market_temperature": temp[0] if temp else None,
        "risk_status": risk[0] if risk else None,
    }
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
