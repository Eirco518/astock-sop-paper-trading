# 架构与数据流

## 设计思路

1. **数据地基优先**：行情走通达信协议直连（免费、快、不用 Key），网页接口只做补充，避免被单一数据源限流卡死。
2. **参谋与执行分离**：选股/评分（KHunter、筛选器）只出候选；买入必须过 SOP 的全部过滤（市况、趋势、资金、事件、涨幅、仓位），脚本是唯一执行者。
3. **盘后批量、盘中只读**：东财/巨潮等网页数据只在收盘后限流拉一次缓存，盘中绝不狂刷（家宽 IP 被东财限流过）。
4. **不造数据**：没有的数据就标降级/中性。北向净流入官方停披露后只做成交额；未覆盖股票资金/事件维保持中性分。
5. **网关稳定性第一**：部署机同时是家庭网关时，重活串行 + 容器限额。曾因并行装两个大件把网关压垮断网约 10 分钟，教训写进 REINSTALL.md。
6. **全程记账**：每笔虚拟交易的理由、价格、费用、盈亏、检查点完成情况都落台账，期末可复盘、可审计。

## 组件清单

| 组件 | 作用 | 端口 | 资源限额（参考） | 数据位置（参考） |
|---|---|---|---|---|
| astock-tdx | 通达信协议 sidecar（Go），行情/K线/全市场统计 | 18889（容器内） | 1G 内存 / 1 CPU，缓存封顶 | 数据盘 tdx-data/ |
| astock-paper | 虚拟盘面板（FastAPI）：指数/自选/K线/筛选/存档/复盘/虚拟账户 | 18888 | 轻量 | 数据盘 astock-paper/data（SQLite） |
| khunter | 选股+五维评分+回测（改造版，见 ATTRIBUTION） | 5001 | 3G 内存 / 1.5 CPU | 数据盘 khunter/data（SQLite 约 1G） |
| em_supplement | 东财资金流/龙虎榜/北向 + 巨潮公告抓取器 | 无（定时任务） | 串行，请求间隔 ≥2.5 秒 | khunter/em_supplement/ |
| qlib | 微软因子研究（Jupyter） | 18886 | 4G 内存 / 2 CPU | 数据盘 qlib/ |
| paper20k.py | SOP 执行脚本（本仓库 scripts/） | 无 | 零依赖 Python | state.json + 台账 md |

## 数据流

```
通达信服务器 ──TCP 7709──> astock-tdx ──> astock-paper 面板 API ──┐
                                    └──> KHunter (shim 喂数)        │
东财公开端点 ──盘后限流──> em_supplement ──> KHunter SQLite        ├─> paper20k.py
巨潮公告 API ──盘后限流──> em_supplement ──> KHunter SQLite        │    (SSH 只读查询)
                                                                   └─> 台账 + 每日报告
```

## 面板 API（paper20k.py 依赖的最小集）

- `GET /api/indices` 指数（注意 change_pct 为百分数值，如 0.65 表示 +0.65%）
- `GET /api/watchlist` 自选及实时价（开盘前价格可能为 0，脚本已做无效价防护）
- `GET /api/stock/{code}` 个股实时行情（price/change_pct/open/high/low/preclose）
- `GET /api/kline/{code}?days=120` 日 K + MA5/20/60（当日 bar 为占位，脚本只用历史 bar 算均线）
- `GET /api/archive` 尾盘筛选存档（14:45 自动存三组：低估值高股息/强势趋势/超跌反弹，含 +1/+5 日收益）

## KHunter SQLite（只读查询）

- `stock_score` 五维评分（technical/moneyflow/fundamental/sector/event/total + veto_flag）
- `stock_fund_flow` 个股资金流日线（主力/超大/大/中/小单）
- `market_index_adx` 指数 ADX 与趋势方向（市况判断用沪深300 000300.SH）
- `billboard_detail` / `stock_lhb` 龙虎榜；`northbound_turnover` / `northbound_top10` 北向成交额
- `stock_announcement` 公告事件（分类后喂事件维）

## 定时任务一览

| 时间 | 任务 | 在哪跑 |
|---|---|---|
| 工作日 08:30 | paper20k checkpoint preopen | 调度主机 |
| 工作日 09:45 | paper20k checkpoint stopcheck | 调度主机 |
| 工作日 14:45 | 面板自动存尾盘筛选 | 面板容器内 |
| 工作日 14:46 | paper20k checkpoint tail | 调度主机 |
| 工作日 15:10 | paper20k checkpoint close | 调度主机 |
| 工作日 15:30 | 东财资金流/龙虎榜/北向批量更新 | 面板机 cron |
| 工作日 15:35 | 公告事件批量更新 | 面板机 cron |
| 期末次日 15:20 | 一月总结报告 | 调度主机 |

## 费用与规则假设

股票：T+1，100 股整数倍，佣金 0.025%（最低 5 元）双向，卖出印花税 0.05%，过户费 0.001% 双向。
ETF/LOF：免印花税、免过户费；跨境/黄金/货币/债券 ETF 为 T+0，境内 ETF 与 LOF（含 QDII-LOF）为 T+1。
执行价含 0.1% 滑点假设。免费行情有延迟，快照价成交是乐观假设，结论要打折看。
