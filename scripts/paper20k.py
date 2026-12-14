#!/usr/bin/env python3
"""2万元虚拟盘一个月 SOP 执行脚本（纯虚拟，不接券商、不下真实单）。
检查点: preopen 08:30 / stopcheck 09:45 / tail 14:46 / close 15:10 (Asia/Shanghai, 工作日)
幂等防重复下单; 每次运行报告漏掉的检查点, 尾盘买入绝不补记倒签;
实时价无效时不交易只告警; 数据源 200.2 面板 API + KHunter SQLite 只读。
"""
import argparse, base64, json, os, subprocess, sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(BASE, "state.json")
LEDGER = os.path.expanduser(os.environ.get("PAPER_LEDGER", "~/workspace/goals/a-200-2/files/虚拟盘2万一月记录.md"))
SSH = ["ssh", "-F", os.environ.get("PAPER_SSH_CONFIG", "/home/hatch/.ssh/config"),
       "-o", "ConnectTimeout=15", os.environ.get("PAPER_SSH_HOST", "istoreos-vm")]
CFG = {
    "capital": float(os.environ.get("PAPER_CAPITAL", "20000")),
    "start": os.environ.get("PAPER_START", "2026-12-14"),
    "end": os.environ.get("PAPER_END", "2027-01-13"),
    "max_positions": 3, "single_cap": 6000.0, "buy_budget": 5000.0,
    "min_trade": 3000.0, "max_total_exposure": 0.80, "weak_exposure": 0.30,
    "stop_pct": -0.05, "take_half_pct": 0.10, "slippage": 0.001,
    "price_min": 3.0, "price_max": 60.0, "max_day_gain_buy": 5.0,
    "commission_rate": 0.00025, "commission_min": 5.0,
    "stamp_rate": 0.0005, "transfer_rate": 0.00001,
}
SLOTS = {"preopen": "08:30", "stopcheck": "09:45", "tail": "14:46", "close": "15:10"}

def now():
    return datetime.now(TZ)

def today():
    return now().date()

def load():
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    return {"cfg": CFG, "cash": CFG["capital"], "positions": {}, "trades": [],
            "nav": [], "checkpoints": {}, "events": [], "benchmark_start": None}

def save(s):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)

def log(s, msg):
    s["events"].append({"ts": now().strftime("%Y-%m-%d %H:%M:%S"), "msg": msg})

def ssh_run(cmd, timeout=60):
    r = subprocess.run(SSH + [cmd], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"SSH失败 rc={r.returncode}: {r.stderr.strip()[:200]}")
    return r.stdout

def panel(path):
    return json.loads(ssh_run(f"curl -s --max-time 25 http://127.0.0.1:18888{path}"))

def valid_codes(codes):
    return [c for c in codes if c.isdigit() and len(c) == 6]

def panel_stocks(codes):
    codes = valid_codes(codes)
    if not codes:
        return {}
    loop = "; ".join(f"curl -s --max-time 15 http://127.0.0.1:18888/api/stock/{c}; echo" for c in codes)
    res = {}
    for line in ssh_run(loop, timeout=120).strip().splitlines():
        try:
            d = json.loads(line)
            if d.get("code"):
                res[d["code"]] = d
        except Exception:
            pass
    return res

def panel_klines(codes):
    codes = valid_codes(codes)
    if not codes:
        return {}
    loop = "; ".join(f"curl -s --max-time 20 'http://127.0.0.1:18888/api/kline/{c}?days=120'; echo" for c in codes)
    res = {}
    for line in ssh_run(loop, timeout=180).strip().splitlines():
        try:
            d = json.loads(line)
            if d.get("code"):
                res[d["code"]] = d.get("bars", [])
        except Exception:
            pass
    return res

def khunter(codes):
    codes = valid_codes(codes)
    py = (
        "import sqlite3,json;"
        "c=sqlite3.connect('file:/app/data/stock_selection.db?mode=ro',uri=True);c.row_factory=sqlite3.Row;"
        f"codes={codes!r};"
        "scores={r['stock_code']:dict(r) for r in c.execute('select * from stock_score where stock_code in (%s)'%','.join('?'*len(codes)),codes)} if codes else {};"
        "fund={};"
        "[fund.setdefault(r['stock_code'],[]).append(r['main_net_flow']) for r in c.execute('select stock_code,main_net_flow from stock_fund_flow where stock_code in (%s) order by flow_date desc'%','.join('?'*len(codes)),codes)] if codes else None;"
        "adx=c.execute(\"select trade_date,adx,trend_direction,close from market_index_adx where index_code='000300.SH' order by trade_date desc limit 1\").fetchone();"
        "print(json.dumps({'scores':scores,'fund3':{k:v[:3] for k,v in fund.items()},'adx':dict(adx) if adx else None},ensure_ascii=False))"
    )
    try:
        b64 = base64.b64encode(py.encode()).decode()
        out = ssh_run(f"docker exec khunter python3 -c \"import base64;exec(base64.b64decode('{b64}'))\"", timeout=60)
        return json.loads(out.strip().splitlines()[-1])
    except Exception as e:
        return {"scores": {}, "fund3": {}, "adx": None, "error": str(e)[:200]}

def fees(amount, side, is_etf=False):
    comm = max(amount * CFG["commission_rate"], CFG["commission_min"])
    stamp = 0 if (is_etf or side == "buy") else amount * CFG["stamp_rate"]
    transfer = 0 if is_etf else amount * CFG["transfer_rate"]
    return round(comm + stamp + transfer, 2)

def is_etf_code(code, name=""):
    return code[:2] in ("51", "15", "16", "18") or "ETF" in name or "LOF" in name

def nav(s, prices):
    mv, stale = 0.0, []
    for code, p in s["positions"].items():
        px = prices.get(code)
        if not px or px <= 0:
            px = p.get("last_price") or p["avg_cost"]
            stale.append(code)
        mv += px * p["qty"]
    return s["cash"] + mv, mv, stale

def record_nav(s, prices, note=""):
    total, mv, stale = nav(s, prices)
    d = today().isoformat()
    entry = {"date": d, "nav": round(total, 2), "cash": round(s["cash"], 2),
             "mv": round(mv, 2), "ret_pct": round((total / CFG["capital"] - 1) * 100, 3),
             "stale": stale, "note": note}
    s["nav"] = [n for n in s["nav"] if n["date"] != d] + [entry]
    return entry

def do_buy(s, code, name, price, reason):
    budget = min(CFG["buy_budget"], CFG["single_cap"], s["cash"] * 0.98)
    exec_px = round(price * (1 + CFG["slippage"]), 3)
    qty = int(budget // (exec_px * 100)) * 100
    if qty < 100:
        return f"放弃买入 {name}({code}): 预算内买不起100股"
    amount = exec_px * qty
    if amount < CFG["min_trade"]:
        return f"放弃买入 {name}({code}): 金额{amount:.0f}低于最低{CFG['min_trade']:.0f}(最低佣金磨损过大)"
    fee = fees(amount, "buy", is_etf_code(code, name))
    if amount + fee > s["cash"]:
        return f"放弃买入 {name}({code}): 现金不足"
    s["cash"] = round(s["cash"] - amount - fee, 2)
    s["positions"][code] = {"name": name, "qty": qty, "avg_cost": round((amount + fee) / qty, 4),
        "entry_date": today().isoformat(), "entry_price": exec_px,
        "stop": round(exec_px * (1 + CFG["stop_pct"]), 3), "reason": reason,
        "last_price": price, "took_half": False, "hold_days": 0}
    s["trades"].append({"date": today().isoformat(), "time": now().strftime("%H:%M"), "side": "buy",
        "code": code, "name": name, "qty": qty, "price": exec_px, "amount": round(amount, 2),
        "fee": fee, "reason": reason})
    return f"买入 {name}({code}) {qty}股 @{exec_px} 金额{amount:.0f} 费用{fee} 止损{s['positions'][code]['stop']} 理由:{reason}"

def do_sell(s, code, qty, price, reason):
    p = s["positions"].get(code)
    if not p:
        return f"无持仓 {code}"
    if p["entry_date"] == today().isoformat() and not is_etf_code(code, p["name"]):
        return f"T+1不可卖 {p['name']}({code})"
    qty = min(qty, p["qty"])
    exec_px = round(price * (1 - CFG["slippage"]), 3)
    amount = exec_px * qty
    fee = fees(amount, "sell", is_etf_code(code, p["name"]))
    pnl = round(amount - fee - p["avg_cost"] * qty, 2)
    s["cash"] = round(s["cash"] + amount - fee, 2)
    s["trades"].append({"date": today().isoformat(), "time": now().strftime("%H:%M"), "side": "sell",
        "code": code, "name": p["name"], "qty": qty, "price": exec_px, "amount": round(amount, 2),
        "fee": fee, "pnl": pnl, "reason": reason})
    if qty >= p["qty"]:
        del s["positions"][code]
    else:
        p["qty"] -= qty
        p["took_half"] = True
    return f"卖出 {p['name']}({code}) {qty}股 @{exec_px} 金额{amount:.0f} 费用{fee} 盈亏{pnl:+.2f} 理由:{reason}"

def candidates(s):
    arch = panel("/api/archive")
    watch = {i["code"] for i in panel("/api/watchlist").get("items", [])}
    by_date = arch.get("by_date", [])
    if not by_date:
        return [], None
    latest = by_date[0]
    out, seen = [], set()
    for scr in latest.get("screeners", []):
        if scr["screener"] not in ("trend", "lowval"):
            continue
        for pick in scr.get("picks", []):
            if pick["code"] in seen or pick["code"] in s["positions"]:
                continue
            seen.add(pick["code"])
            out.append({**pick, "screener": scr["screener"], "in_watch": pick["code"] in watch})
    return out, latest.get("data_date")

def evaluate(s, cand):
    codes = [c["code"] for c in cand[:15]]
    quotes = panel_stocks(codes)
    klines = panel_klines(codes)
    kh = khunter(codes)
    adx = kh.get("adx") or {}
    weak = (adx.get("trend_direction") == "空头")
    scored = []
    for c in cand[:15]:
        code = c["code"]
        q = quotes.get(code, {})
        px, chg = q.get("price") or 0, q.get("change_pct")
        reasons, rejects = [], []
        if px <= 0:
            rejects.append("实时价无效")
        elif not (CFG["price_min"] <= px <= CFG["price_max"]):
            rejects.append(f"价格{px}不在{CFG['price_min']:.0f}-{CFG['price_max']:.0f}元")
        if chg is not None and chg > CFG["max_day_gain_buy"]:
            rejects.append(f"当日已涨{chg:.1f}%不追")
        if chg is not None and chg < -5:
            rejects.append(f"当日跌{chg:.1f}%弱势")
        bars = [b for b in klines.get(code, []) if b["date"] < today().isoformat()]
        ma5 = bars[-1].get("ma5") if bars else None
        ma20 = bars[-1].get("ma20") if bars else None
        if ma20 and px and px < ma20:
            rejects.append("现价在MA20下方")
        if ma5 and ma20 and ma5 < ma20:
            rejects.append("MA5<MA20趋势未顺")
        if (c.get("metrics", {}).get("amount") or 0) < 5e7:
            rejects.append("成交额过低流动性差")
        fund3 = kh.get("fund3", {}).get(code, [])
        if len(fund3) >= 3 and all((x or 0) < 0 for x in fund3[:3]):
            rejects.append("主力连续3日净流出")
        sc = kh.get("scores", {}).get(code)
        if sc and sc.get("veto_flag"):
            rejects.append(f"KHunter否决:{sc.get('veto_reason')}")
        score = 0
        if c["screener"] == "trend":
            score += 30; reasons.append("强势趋势筛选")
        else:
            score += 15; reasons.append("低估值高股息筛选")
        if c["in_watch"]:
            score += 15; reasons.append("在自选名单")
        if ma5 and ma20 and ma5 > ma20:
            score += 15; reasons.append("MA5>MA20")
        if fund3 and (fund3[0] or 0) > 0:
            score += 15; reasons.append("主力净流入")
        if sc and sc.get("total_score"):
            score += min(sc["total_score"] / 5, 15); reasons.append(f"五维总分{sc['total_score']}")
        if chg is not None and 0 <= chg <= 3:
            score += 10; reasons.append(f"当日涨幅温和{chg:.1f}%")
        scored.append({"cand": c, "price": px, "change_pct": chg, "score": round(score, 1),
                       "reasons": reasons, "rejects": rejects})
    scored.sort(key=lambda x: -x["score"])
    return scored, weak, adx

def check_sells(s, slot):
    msgs = []
    if not s["positions"]:
        return msgs
    codes = list(s["positions"].keys())
    quotes = panel_stocks(codes)
    klines = panel_klines(codes)
    for code, p in list(s["positions"].items()):
        px = quotes.get(code, {}).get("price") or 0
        if px <= 0:
            msgs.append(f"⚠️ {p['name']}({code}) 实时价无效, 本检查点不做卖出判断")
            continue
        p["last_price"] = px
        bars = [b for b in klines.get(code, []) if b["date"] < today().isoformat()]
        ma5 = bars[-1].get("ma5") if bars else None
        ma20 = bars[-1].get("ma20") if bars else None
        ret = px / p["avg_cost"] - 1
        if px <= p["stop"]:
            msgs.append(do_sell(s, code, p["qty"], px, f"触发止损{px}<={p['stop']}"))
        elif ma20 and px < ma20 and slot == "tail":
            msgs.append(do_sell(s, code, p["qty"], px, f"尾盘跌破MA20({ma20})"))
        elif ret >= CFG["take_half_pct"] and not p["took_half"] and p["qty"] >= 200:
            msgs.append(do_sell(s, code, (p["qty"] // 200) * 100, px, f"涨幅{ret*100:.1f}%止盈一半"))
        elif ret >= CFG["take_half_pct"] and ma5 and px < ma5 and slot == "tail":
            msgs.append(do_sell(s, code, p["qty"], px, f"盈利{ret*100:.1f}%后跌破MA5移动止盈"))
        elif p["hold_days"] >= 10:
            msgs.append(do_sell(s, code, p["qty"], px, "持有满10个交易日时间止损"))
        elif p["hold_days"] >= 5 and ret < 0.02 and slot == "tail":
            msgs.append(do_sell(s, code, p["qty"], px, f"持有{p['hold_days']}日涨幅{ret*100:.1f}%<2%时间止损"))
        else:
            msgs.append(f"持有 {p['name']}({code}) {p['qty']}股 现价{px} 浮盈{ret*100:+.2f}% 止损{p['stop']} 第{p['hold_days']}日")
    return msgs

def missed_slots(s):
    missed, d = [], date.fromisoformat(CFG["start"])
    while d <= today():
        if d.weekday() < 5:
            for slot, t in SLOTS.items():
                slot_dt = datetime.fromisoformat(f"{d.isoformat()}T{t}:00").replace(tzinfo=TZ)
                if slot_dt < now() - timedelta(minutes=20):
                    if s["checkpoints"].get(d.isoformat(), {}).get(slot) is None:
                        missed.append(f"{d.isoformat()} {slot}({t})")
        d += timedelta(days=1)
    return missed

def checkpoint(slot):
    s = load()
    d = today().isoformat()
    lines = []
    if today().weekday() >= 5:
        print(f"{d} 周末休市, 跳过 {slot}")
        return
    if d < CFG["start"] or d > CFG["end"]:
        print(f"{d} 不在运行期 {CFG['start']}~{CFG['end']}, 跳过")
        return
    done = s["checkpoints"].setdefault(d, {})
    if done.get(slot):
        print(f"{d} {slot} 已执行过({done[slot]}), 幂等跳过, 不重复下单")
        return
    missed = [m for m in missed_slots(s) if m != f"{d} {slot}({SLOTS[slot]})"]
    if missed:
        lines.append("⚠️ 此前漏掉的检查点: " + ", ".join(missed) + " (漏掉的尾盘买入不补记)")
    try:
        idx = panel("/api/indices").get("indices", [])
        idx_ok = [i for i in idx if (i.get("price") or 0) > 0]
        lines.append("指数: " + (", ".join(f"{i['name']}{i['price']}({i['change_pct']:+.2f}%)" for i in idx_ok) or "⚠️指数数据无效"))
        if s["benchmark_start"] is None and idx_ok:
            sse = next((i for i in idx_ok if i["code"] == "000001"), idx_ok[0])
            s["benchmark_start"] = {"date": d, "code": sse["code"], "name": sse["name"], "price": sse["price"]}
        if slot == "preopen":
            cand, arch_date = candidates(s)
            adx = khunter([]).get("adx") or {}
            weak = adx.get("trend_direction") == "空头"
            lines.append(f"市况(沪深300 ADX {adx.get('adx')} {adx.get('trend_direction')} 数据{adx.get('trade_date')}): "
                         + ("弱市, 总仓位上限30%" if weak else "中性/强市, 总仓位上限80%"))
            lines.append(f"候选池(存档{arch_date}): {len(cand)}只, 自选重叠{sum(c['in_watch'] for c in cand)}只; 今日只观察, 14:46尾盘才决策买入")
            lines += check_sells(s, slot) if s["positions"] else ["当前空仓"]
        elif slot == "stopcheck":
            lines += check_sells(s, slot) if s["positions"] else ["空仓, 无止损检查对象; 开盘半小时不买入(SOP)"]
        elif slot == "tail":
            lines += check_sells(s, slot)
            total, mv, _ = nav(s, {c: p.get("last_price") or 0 for c, p in s["positions"].items()})
            cand, arch_date = candidates(s)
            scored, weak, adx = evaluate(s, cand)
            cap = CFG["weak_exposure"] if weak else CFG["max_total_exposure"]
            lines.append(f"尾盘评估(存档{arch_date}, 弱市={weak}, 仓位上限{cap*100:.0f}%):")
            for x in scored[:5]:
                c = x["cand"]
                lines.append(f"  {c['name']}({c['code']}) 价{x['price']} 涨{x['change_pct']}% 分{x['score']} "
                             f"{'/'.join(x['reasons'])}" + (f" 否决:{';'.join(x['rejects'])}" if x["rejects"] else ""))
            best = next((x for x in scored if not x["rejects"] and x["score"] >= 45), None)
            if len(s["positions"]) >= CFG["max_positions"]:
                lines.append(f"已持{len(s['positions'])}只达上限, 今日不买")
            elif total > 0 and mv / total >= cap:
                lines.append(f"仓位{mv/total*100:.0f}%达上限, 今日不买")
            elif best is None:
                lines.append("无候选通过全部过滤(或评分<45), 今日不买, 宁缺毋滥")
            else:
                c = best["cand"]
                lines.append(do_buy(s, c["code"], c["name"], best["price"],
                                    f"{'/'.join(best['reasons'])} 评分{best['score']}"))
        elif slot == "close":
            prices = {}
            if s["positions"]:
                quotes = panel_stocks(list(s["positions"].keys()))
                for code, p in s["positions"].items():
                    px = quotes.get(code, {}).get("price") or 0
                    if px > 0:
                        p["last_price"] = px
                    if p["entry_date"] < d:
                        p["hold_days"] += 1
                    prices[code] = px
            entry = record_nav(s, prices, note="收盘估值")
            lines.append(f"收盘净值 {entry['nav']}元 (现金{entry['cash']} 持仓市值{entry['mv']}) "
                         f"累计收益{entry['ret_pct']:+.3f}%"
                         + (f" ⚠️估值用旧价:{entry['stale']}" if entry["stale"] else ""))
            for code, p in s["positions"].items():
                lines.append(f"  持仓 {p['name']}({code}) {p['qty']}股 成本{p['avg_cost']} 现价{p.get('last_price')} 第{p['hold_days']}日")
    except Exception as e:
        lines.append(f"❌ 检查点执行失败: {e} (不编造数据, 下一检查点重试并报告漏项)")
        log(s, f"[{slot}] 失败: {e}")
        save(s)
        write_ledger(s)
        print("\n".join(lines))
        sys.exit(1)
    done[slot] = now().strftime("%H:%M:%S")
    for m in lines:
        log(s, f"[{slot}] {m}")
    save(s)
    write_ledger(s)
    print(f"【2万虚拟盘 {d} {slot}】\n" + "\n".join(lines))

def write_ledger(s):
    total = s["nav"][-1]["nav"] if s["nav"] else CFG["capital"]
    ret = (total / CFG["capital"] - 1) * 100
    out = [f"# 虚拟盘 2万一月记录（{CFG['start']} ~ {CFG['end']}）", "",
           "> 纯虚拟盘，按 SOP 自动执行脚本记录。不接券商、不下真实单。原始资金 20,000 元。",
           f"> 2万适配规则：最多{CFG['max_positions']}只、单票上限{CFG['single_cap']:.0f}元、单次买入约{CFG['buy_budget']:.0f}元、"
           f"最低成交{CFG['min_trade']:.0f}元（摊薄最低佣金）、股价{CFG['price_min']:.0f}-{CFG['price_max']:.0f}元、止损-5%、+10%止盈、滑点假设0.1%。",
           "> 每日检查点：08:30 盘前 / 09:45 止损检查 / 14:46 尾盘决策 / 15:10 收盘估值。漏掉的检查点会在台账和报告中标出，尾盘买入不补记。", "",
           f"**当前净值 {total:.2f} 元，累计收益 {ret:+.3f}%，现金 {s['cash']:.2f} 元**", "",
           "## 持仓", ""]
    if s["positions"]:
        out += ["| 代码 | 名称 | 股数 | 成本 | 最近价 | 止损 | 买入日 | 理由 |", "|---|---|---|---|---|---|---|---|"]
        for code, p in s["positions"].items():
            out.append(f"| {code} | {p['name']} | {p['qty']} | {p['avg_cost']} | {p.get('last_price')} | {p['stop']} | {p['entry_date']} | {p['reason']} |")
    else:
        out.append("空仓")
    out += ["", "## 交易记录", ""]
    if s["trades"]:
        out += ["| 日期 | 时间 | 方向 | 代码 | 名称 | 股数 | 价格 | 金额 | 费用 | 盈亏 | 理由 |",
                "|---|---|---|---|---|---|---|---|---|---|---|"]
        for t in s["trades"]:
            out.append(f"| {t['date']} | {t['time']} | {t['side']} | {t['code']} | {t['name']} | {t['qty']} | {t['price']} | {t['amount']} | {t['fee']} | {t.get('pnl','')} | {t['reason']} |")
    else:
        out.append("暂无交易")
    out += ["", "## 每日净值", "", "| 日期 | 净值 | 现金 | 持仓市值 | 累计收益% | 备注 |", "|---|---|---|---|---|---|"]
    for n in s["nav"]:
        out.append(f"| {n['date']} | {n['nav']} | {n['cash']} | {n['mv']} | {n['ret_pct']} | {n['note']}{' 旧价:'+','.join(n['stale']) if n['stale'] else ''} |")
    out += ["", "## 检查点完成情况", ""]
    for d in sorted(s["checkpoints"]):
        done = s["checkpoints"][d]
        out.append(f"- {d}: " + ", ".join(f"{slot}={'✓'+done[slot] if done.get(slot) else '漏'}" for slot in SLOTS))
    out += ["", "## 运行日志（最近60条）", ""]
    out += [f"- {e['ts']} {e['msg']}" for e in s["events"][-60:]]
    with open(LEDGER, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")

def report():
    s = load()
    total = s["nav"][-1]["nav"] if s["nav"] else CFG["capital"]
    sells = [t for t in s["trades"] if t["side"] == "sell"]
    wins = [t for t in sells if t.get("pnl", 0) > 0]
    print(f"运行期 {CFG['start']}~{CFG['end']} 原始资金{CFG['capital']:.0f} 当前净值{total:.2f} "
          f"收益率{(total/CFG['capital']-1)*100:+.3f}% 现金{s['cash']:.2f} 持仓{len(s['positions'])}只 "
          f"交易{len(s['trades'])}笔 卖出{len(sells)}笔 胜率{(len(wins)/len(sells)*100 if sells else 0):.0f}% "
          f"总费用{sum(t['fee'] for t in s['trades']):.2f}元")
    print("漏掉的检查点:", missed_slots(s) or "无")
    write_ledger(s)
    print("台账:", LEDGER)

def selftest():
    s = {"cfg": CFG, "cash": 20000.0, "positions": {}, "trades": [], "nav": [],
         "checkpoints": {}, "events": [], "benchmark_start": None}
    print(do_buy(s, "600219", "南山铝业", 4.22, "自测"))
    assert s["positions"]["600219"]["qty"] >= 1000
    print(do_sell(s, "600219", 100, 4.50, "自测T+1应拒绝"))
    s["positions"]["600219"]["entry_date"] = "2026-12-11"
    print(do_sell(s, "600219", s["positions"]["600219"]["qty"], 4.50, "自测卖出"))
    assert not s["positions"] and s["cash"] > 19000
    print("selftest OK, cash=", s["cash"])

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init"); sub.add_parser("status"); sub.add_parser("report"); sub.add_parser("selftest")
    cp = sub.add_parser("checkpoint"); cp.add_argument("slot", choices=list(SLOTS))
    a = ap.parse_args()
    if a.cmd == "init":
        s = load()
        if not s["events"]:
            log(s, f"初始化: 原始资金{CFG['capital']:.0f}元 运行期{CFG['start']}~{CFG['end']}")
            record_nav(s, {}, note="初始资金")
        save(s); write_ledger(s); report()
    elif a.cmd == "checkpoint":
        checkpoint(a.slot)
    elif a.cmd == "selftest":
        selftest()
    else:
        report()
