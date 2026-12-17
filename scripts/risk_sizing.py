#!/usr/bin/env python3
"""风险定仓影子核算（缺口5）：按单笔风险预算反推股数，只建议、不下单。

影子报告声明：本脚本仅作影子核算与复盘对照，不改变任何现有决策规则——
不改变 paper20k 脚本的选股/买卖规则（运行中规则不中途改），
不改变面板虚拟盘已定的止损/止盈/时间止损，也不自动触发任何交易。
是否把风险定仓纳入正式 SOP，须经复盘验证后由用户决定。

用法: python3 risk_sizing.py 资金 现价 止损价 [单笔风险比例] [单票仓位上限比例]
示例: python3 risk_sizing.py 20000 64.99 61.74
      python3 risk_sizing.py 20000 64.99 61.74 0.01 0.35
"""
import math
import sys
from decimal import ROUND_HALF_UP, Decimal


def _round2(x):
    """四舍五入到 2 位小数（避免 1.625 显示成 1.62 这类浮点舍入）。"""
    return float(Decimal(str(round(x, 6))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP))


def position_size(capital, price, stop_price, risk_pct=0.01, lot=100,
                  max_position_pct=0.35):
    """按风险预算定仓，返回 dict。

    逻辑：理论股数 = 风险预算 / 每股止损距离，向下取整到整手；
    再与单票仓位上限允许的整手股数取小。任一约束使结果不足一手时
    建议股数为 0（不硬凑一手），并在结果里标明原因。
    """
    if capital <= 0:
        raise ValueError("资金必须为正数")
    if price <= 0:
        raise ValueError("现价必须为正数")
    if stop_price <= 0:
        raise ValueError("止损价必须为正数")
    if stop_price >= price:
        raise ValueError("止损价必须低于现价（本函数只处理做多定仓）")
    if not (0 < risk_pct < 1):
        raise ValueError("单笔风险比例须在 0 与 1 之间，如 0.01 表示 1%")
    if not (0 < max_position_pct <= 1):
        raise ValueError("单票仓位上限比例须在 0 与 1 之间，如 0.35 表示 35%")
    if lot <= 0:
        raise ValueError("每手股数必须为正整数")

    risk_budget = capital * risk_pct
    risk_per_share = price - stop_price
    stop_distance_pct = risk_per_share / price

    theoretical_shares = risk_budget / risk_per_share
    risk_lot_shares = int(math.floor(theoretical_shares / lot)) * lot

    max_amount = capital * max_position_pct
    cap_lot_shares = int(math.floor(max_amount / price / lot)) * lot

    shares = min(risk_lot_shares, cap_lot_shares)
    capped_by_position = cap_lot_shares < risk_lot_shares
    insufficient_one_lot = shares < lot

    amount = shares * price
    max_loss = shares * risk_per_share

    # 一手参考值：不足一手时用来量化"硬买一手"的实际风险
    one_lot_amount = lot * price
    one_lot_loss = lot * risk_per_share

    return {
        "capital": capital,
        "price": price,
        "stop_price": stop_price,
        "risk_pct": risk_pct,
        "lot": lot,
        "max_position_pct": max_position_pct,
        "risk_budget": risk_budget,
        "risk_per_share": risk_per_share,
        "stop_distance_pct": stop_distance_pct,
        "theoretical_shares": theoretical_shares,
        "risk_lot_shares": risk_lot_shares,
        "cap_lot_shares": cap_lot_shares,
        "shares": shares,
        "amount": amount,
        "position_pct": amount / capital if capital else 0.0,
        "max_loss": max_loss,
        "max_loss_pct": max_loss / capital if capital else 0.0,
        "capped_by_position": capped_by_position,
        "insufficient_one_lot": insufficient_one_lot,
        "one_lot_amount": one_lot_amount,
        "one_lot_position_pct": one_lot_amount / capital,
        "one_lot_loss": one_lot_loss,
        "one_lot_loss_pct": one_lot_loss / capital,
        # 至少买一手且不超风险预算时，每股止损距离的上限
        "max_risk_per_share_for_one_lot": risk_budget / lot,
        # 至少买一手且不超仓位上限时，股价的上限
        "max_price_for_one_lot_by_cap": max_amount / lot,
    }


def shadow_report(r):
    lines = []
    lines.append("【风险定仓影子报告】只建议、不改变任何现有决策规则，不自动下单")
    lines.append(
        "输入: 资金%.2f元 现价%.2f 止损价%.2f 单笔风险%.2f%% 单票仓位上限%.0f%% 每手%d股"
        % (r["capital"], r["price"], r["stop_price"], r["risk_pct"] * 100,
           r["max_position_pct"] * 100, r["lot"]))
    lines.append(
        "风险预算: %.2f元; 每股止损距离: %.2f元（%.2f%%）"
        % (r["risk_budget"], r["risk_per_share"], r["stop_distance_pct"] * 100))
    lines.append(
        "理论股数: %.1f股（约%d股）→ 按整手向下取整: %d股"
        % (r["theoretical_shares"], int(r["theoretical_shares"]),
           r["risk_lot_shares"]))
    lines.append(
        "仓位上限允许: %d股（上限金额%.2f元）; 是否被仓位上限截断: %s"
        % (r["cap_lot_shares"], r["capital"] * r["max_position_pct"],
           "是" if r["capped_by_position"] else "否"))
    if r["insufficient_one_lot"]:
        lines.append(
            "建议股数: 0股（不足一手，不硬凑）——风险预算连一手都覆盖不了")
        lines.append(
            "一手参考: %d股 金额%.2f元 仓位%.2f%% 单笔最大亏损%.2f元（占资金%.2f%%，"
            "为风险预算的%.2f倍）"
            % (r["lot"], r["one_lot_amount"],
               _round2(r["one_lot_position_pct"] * 100),
               r["one_lot_loss"], _round2(r["one_lot_loss_pct"] * 100),
               _round2(r["one_lot_loss"] / r["risk_budget"])
               if r["risk_budget"] else 0))
        lines.append(
            "约束反推: 至少一手且不超风险预算 → 每股止损距离须≤%.2f元；"
            "至少一手且不超仓位上限 → 股价须≤%.2f元"
            % (r["max_risk_per_share_for_one_lot"],
               r["max_price_for_one_lot_by_cap"]))
    else:
        lines.append(
            "建议股数: %d股 金额%.2f元 仓位%.2f%% 单笔最大亏损%.2f元（占资金%.2f%%）"
            % (r["shares"], r["amount"], r["position_pct"] * 100,
               r["max_loss"], r["max_loss_pct"] * 100))
    lines.append(
        "注: 最大亏损未计费用与跳空滑点，实际亏损可能大于上述数字；"
        "本报告为影子核算，现有持仓与规则不变。")
    return "\n".join(lines)


def main(argv):
    if len(argv) < 4:
        print(__doc__.strip())
        return 2
    try:
        capital = float(argv[1])
        price = float(argv[2])
        stop_price = float(argv[3])
        risk_pct = float(argv[4]) if len(argv) > 4 else 0.01
        max_position_pct = float(argv[5]) if len(argv) > 5 else 0.35
        result = position_size(capital, price, stop_price,
                               risk_pct=risk_pct,
                               max_position_pct=max_position_pct)
    except ValueError as exc:
        print("参数错误: %s" % exc)
        return 2
    print(shadow_report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
