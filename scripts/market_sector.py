#!/usr/bin/env python3
"""市场层+板块层简报: 全市场宽度 + 板块持续性排名. 数据: 200.2 astock-paper快照(TDX)+KHunter板块映射. 只读.
用法: python3 market_sector.py [关注代码...]"""
import json, os, statistics, subprocess, sys
from collections import defaultdict

SSH = ["ssh"] + (["-F", os.environ["PAPER_SSH_CONFIG"]] if os.environ.get("PAPER_SSH_CONFIG") else []) + ["-o", "ConnectTimeout=15", os.environ.get("PAPER_SSH_HOST", "istoreos-vm")]
JUNK = ("昨日", "昨曾", "社保", "承诺", "通达信", "融资融券", "沪股通", "深股通", "MSCI", "标普", "富时", "证金", "汇金", "养老", "QFII", "预盈", "预亏", "增持", "减持", "回购", "破净", "低价", "高价", "次新")


def remote(cmd):
    r = subprocess.run(SSH + [cmd], capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError("remote fail: " + r.stderr[-300:])
    return r.stdout


def fetch():
    snap = remote("docker exec astock-paper python3 -c \""
                  "from app import main; import json;"
                  "s=main.get_snapshot();"
                  "print(json.dumps({'fetched_at':s['fetched_at'],'rows':[[r['code'],r['name'],r['price'],round(r['change_pct'] or 0,2),r['amount'] or 0,r['chg5'],r['chg20']] for r in s['rows']]}))\"")
    sect = remote("docker exec khunter python3 -c \""
                  "import sqlite3,json;"
                  "c=sqlite3.connect('file:/app/data/stock_selection.db?mode=ro',uri=True);"
                  "print(json.dumps({'sectors':c.execute('SELECT sector_code,sector_name,sector_type FROM stock_sector').fetchall(),"
                  "'map':c.execute('SELECT stock_code,sector_code FROM stock_sector_mapping').fetchall()}))\"")
    return json.loads(snap), json.loads(sect)


def med(xs):
    return statistics.median(xs) if xs else 0.0


def main():
    watch = sys.argv[1:]
    snap, sect = fetch()
    rows = [r for r in snap["rows"] if r[2] and r[2] > 0]
    chg = [r[3] for r in rows]
    up = sum(1 for c in chg if c > 0.01)
    dn = sum(1 for c in chg if c < -0.01)
    flat = len(rows) - up - dn
    amt = sum(r[4] for r in rows) / 1e8
    lim_up = sum(1 for r in rows if r[3] >= 9.5)
    lim_dn = sum(1 for r in rows if r[3] <= -9.5)
    strong = sum(1 for c in chg if c >= 5)
    weak = sum(1 for c in chg if c <= -5)
    chg5 = [r[5] for r in rows if r[5] is not None]
    print("【市场层】快照 %s 样本%d只: 上涨%d / 下跌%d / 平盘%d, 涨跌比%.2f, 中位涨跌%+.2f%%, 两市成交额约%.0f亿, 涨停近似(>=9.5%%)%d家, 跌停近似(<=-9.5%%)%d家, 强势(>=5%%)%d只, 弱势(<=-5%%)%d只, 近5日中位%+.2f%%"
          % (snap["fetched_at"], len(rows), up, dn, flat, up / max(dn, 1), med(chg), amt, lim_up, lim_dn, strong, weak, med(chg5)))
    if up > dn * 1.5 and lim_up > lim_dn * 3:
        mood = "进攻(赚钱效应扩散)"
    elif dn > up * 1.5 or lim_dn > lim_up * 3:
        mood = "防守(亏钱效应占优)"
    else:
        mood = "震荡分化"
    print("市场状态判断: " + mood)

    by_code = {r[0]: r for r in rows}
    sec_info = {s[0]: (s[1], s[2]) for s in sect["sectors"]}
    members = defaultdict(list)
    for code, scode in sect["map"]:
        if code in by_code:
            members[scode].append(by_code[code])
    scored = []
    for scode, mem in members.items():
        name, typ = sec_info.get(scode, ("?", "?"))
        if not (10 <= len(mem) <= 300) or any(j in name for j in JUNK):
            continue
        m_chg = med([r[3] for r in mem])
        up_ratio = sum(1 for r in mem if r[3] > 0.01) / len(mem)
        m5 = med([r[5] for r in mem if r[5] is not None])
        m20 = med([r[6] for r in mem if r[6] is not None])
        s_amt = sum(r[4] for r in mem) / 1e8
        n_strong = sum(1 for r in mem if r[3] >= 5)
        score = m_chg + m5 / 2 + (up_ratio - 0.5) * 4
        scored.append(dict(name=name, typ=typ, n=len(mem), m_chg=m_chg, up=up_ratio,
                           m5=m5, m20=m20, amt=s_amt, strong=n_strong, score=score, code=scode))
    scored.sort(key=lambda x: -x["score"])
    print("【板块层·持续强】(分=今日中位+5日中位/2+上涨占比权重, 已滤垃圾板块; 板块成交额为快照聚合代理, 非资金净流入)")
    for s in scored[:8]:
        print("  %s(%d只): 今日中位%+.2f%% 上涨占比%.0f%% 5日中位%+.2f%% 20日中位%+.2f%% 成交%.0f亿 强势%d只"
              % (s["name"], s["n"], s["m_chg"], s["up"] * 100, s["m5"], s["m20"], s["amt"], s["strong"]))
    print("【板块层·持续弱】")
    for s in scored[-5:]:
        print("  %s(%d只): 今日中位%+.2f%% 上涨占比%.0f%% 5日中位%+.2f%%"
              % (s["name"], s["n"], s["m_chg"], s["up"] * 100, s["m5"]))

    for code in watch:
        r = by_code.get(code)
        if not r:
            print("【关注 %s】快照无此代码" % code)
            continue
        mine = [s for s in scored if any(m[0] == code for m in members[s["code"]])]
        mine.sort(key=lambda x: -x["score"])
        print("【关注 %s %s】现价%s 今日%+.2f%% 5日%s%% 20日%s%%; 所属板块强弱:" % (r[1], code, r[2], r[3], r[5], r[6]))
        for s in mine[:5]:
            rank = scored.index(s) + 1
            print("  %s: 排名%d/%d 今日中位%+.2f%% 上涨占比%.0f%% 5日中位%+.2f%%"
                  % (s["name"], rank, len(scored), s["m_chg"], s["up"] * 100, s["m5"]))


if __name__ == "__main__":
    main()
