#!/usr/bin/env python3
"""选股 -> 交易计划 + 狩猎跟踪同步（纯虚拟计划，不下单）。

背景（2026-12-18 实查）：
- KHunter 狩猎跟踪页调用 /api/khunter/track，读的是 khunter 表
  （dao.query_by_date），不是 trading_plan。盘后流水线只写
  stock_selection_record，所以跟踪页一直空。
- trading_plan 是交易计划表（生成计划弹窗/导出用），原生
  TradingPlanGenerator.generate() 只算不落库，表一直 0 条。
本脚本在评分后运行，一次补齐两边：
1. 当日选股按评分 Top10 -> trading_plan：买入区间/支撑/止损/止盈/
   持有天数，价格口径同 target_range.py（ATR 波动带 + swing 支撑压力，
   止盈封顶 +6% 与压力位，止损取 -5%/MA5/1ATR 中最紧）。
2. 当日全部选股 -> khunter 表（hunting_date=选股日，
   current_price=选入价），跟踪页据此算当前/最高收益。
幂等：同 hunting_date 先删后插。评分无硬门槛（弱市最高分可能仅 ~50），
Top10 只是跟踪样本，remark 如实标注评分与「纯虚拟计划」。
在 khunter 容器内运行：python3 /app/data/gen_trading_plan.py [YYYY-MM-DD]
"""
import datetime
import sqlite3
import sys

DB = "/app/data/stock_selection.db"
TOP_N = 10
HOLD_DAYS = 5          # 2-5 天短线，5 天硬时间止损
POSITION_RATIO = 5     # %，与原生生成器 DEFAULT_POSITION_RATIO 一致


def atr14(bars):
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if not trs:
        return 0.0
    if len(trs) < 14:
        return sum(trs) / len(trs)
    a = sum(trs[:14]) / 14
    for tr in trs[14:]:
        a = (a * 13 + tr) / 14
    return a


def swings(bars, win=3):
    highs, lows = [], []
    for i in range(win, len(bars) - win):
        seg = bars[i - win:i + win + 1]
        if bars[i]["high"] == max(b["high"] for b in seg):
            highs.append(bars[i]["high"])
        if bars[i]["low"] == min(b["low"] for b in seg):
            lows.append(bars[i]["low"])
    return highs, lows


def analyze(bars):
    """同 target_range.analyze 口径，输入本地 stock_kline 日线。"""
    bars = [b for b in bars if b.get("close")]
    if len(bars) < 20:
        return None
    last = bars[-1]
    close = last["close"]
    atr = atr14(bars)
    ma = lambda n: sum(b["close"] for b in bars[-n:]) / n
    ma5, ma20 = ma(5), ma(20)
    highs, lows = swings(bars[-60:])
    res = sorted(h for h in highs if h > close * 1.005)
    sup = sorted((l for l in lows if l < close * 0.995), reverse=True)
    resistance = min(res[0], max(b["high"] for b in bars[-20:])) if res \
        else max(b["high"] for b in bars[-20:])
    recent_high = max(b["high"] for b in bars[-6:-1])
    if close * 1.005 < recent_high < resistance:
        resistance = recent_high
    support = max(sup[0] if sup else 0,
                  ma20 if ma20 < close else 0,
                  min(b["low"] for b in bars[-10:]))
    t_lo = min(close + 0.8 * atr, resistance)
    t_hi = min(close + 1.5 * atr, max(resistance, close * 1.02), close * 1.06)
    if t_hi < t_lo:
        t_hi = t_lo
    stop = max(ma5 * 0.99, close - 1.0 * atr, close * 0.95)
    if stop >= close:            # 极端波动下止损不高于现价，退回 -5%
        stop = close * 0.95
    return dict(close=close, atr=atr, ma5=ma5, resistance=resistance,
                support=support, t_lo=t_lo, t_hi=t_hi, stop=stop)


def next_weekday(d):
    d += datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d += datetime.timedelta(days=1)
    return d


def main():
    hunting = sys.argv[1] if len(sys.argv) > 1 else datetime.date.today().isoformat()
    plan_date = next_weekday(datetime.date.fromisoformat(hunting)).isoformat()
    c = sqlite3.connect(DB, timeout=60)
    c.row_factory = sqlite3.Row
    sel = c.execute(
        "SELECT * FROM stock_selection_record WHERE selection_date=? "
        "ORDER BY score DESC", (hunting,)).fetchall()
    if not sel:
        print("no selection for", hunting, "- nothing to do")
        return
    print("selection", hunting, len(sel), "score range",
          sel[-1]["score"], "-", sel[0]["score"], "plan_date", plan_date)

    def bars_of(code):
        rows = c.execute(
            "SELECT date,open,high,low,close,volume FROM stock_kline "
            "WHERE code=? AND date<=? ORDER BY date DESC LIMIT 90",
            (code, hunting)).fetchall()
        return [dict(r) for r in reversed(rows)]

    # --- 1. 全部选股同步 khunter 表（狩猎跟踪/狩猎场查询读这张表）
    c.execute("DELETE FROM khunter WHERE hunting_date=?", (hunting,))
    n_track = 0
    for r in sel:
        a = analyze(bars_of(r["stock_code"]))
        price = float(r["selection_price"])
        support = round(a["support"], 2) if a else round(price * 0.95, 2)
        buy_lo = round(max(support, price * 0.97), 2)
        buy_hi = round(price * 1.01, 2)
        c.execute(
            "INSERT INTO khunter (stock_code,stock_name,industry,sector,"
            "key_date,hunting_date,strategy_name,support_level,current_price,"
            "price_diff,price_diff_percent,buy_range,score,score_date,"
            "selection_record_id,timing_strategy,timing_signal) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r["stock_code"], r["stock_name"], r["industry"], r["sector"],
             hunting, hunting, r["strategy_name"], support, price,
             round(price - support, 2),
             round((price / support - 1) * 100, 2) if support else 0,
             f"{buy_lo}-{buy_hi}", r["score"], hunting, r["id"],
             "support", "选股流水线同步（虚拟跟踪）"))
        n_track += 1

    # --- 2. 评分 Top10 生成交易计划
    c.execute("DELETE FROM trading_plan WHERE hunting_date=?", (hunting,))
    weak = "弱市评分偏低，仅跟踪样本；" if (sel[0]["score"] or 0) < 55 else ""
    n_plan = 0
    for rank, r in enumerate(sel[:TOP_N], 1):
        a = analyze(bars_of(r["stock_code"]))
        if not a:
            print("skip (kline<20)", r["stock_code"])
            continue
        price = float(r["selection_price"])
        buy_lo = round(max(a["support"], price * 0.97), 2)
        buy_hi = round(price * 1.01, 2)
        remark = (f"评分{r['score']} 排名{rank}/{len(sel)} 策略:{r['strategy_name']}；"
                  f"{weak}目标区间{a['t_lo']:.2f}~{a['t_hi']:.2f}"
                  f"（压力{a['resistance']:.2f}，止盈封顶+6%）；"
                  f"持有2-{HOLD_DAYS}天；纯虚拟计划，不下单")
        c.execute(
            "INSERT INTO trading_plan (plan_date,hunting_date,stock_code,"
            "stock_name,buy_lower_price,buy_upper_price,position_ratio,"
            "support_level,stop_loss_price,take_profit_price,hold_days,remark) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (plan_date, hunting, r["stock_code"], r["stock_name"],
             buy_lo, buy_hi, POSITION_RATIO, round(a["support"], 2),
             round(a["stop"], 2), round(a["t_hi"], 2), HOLD_DAYS, remark))
        n_plan += 1
        print(f"plan {rank} {r['stock_code']} {r['stock_name']} score={r['score']} "
              f"close={price:.2f} buy={buy_lo}-{buy_hi} stop={a['stop']:.2f} "
              f"target={a['t_lo']:.2f}~{a['t_hi']:.2f}")
    c.commit()
    print("khunter synced", n_track, "plans", n_plan,
          "trading_plan total",
          c.execute("SELECT COUNT(*) FROM trading_plan").fetchone()[0])
    print("DONE")


if __name__ == "__main__":
    main()
