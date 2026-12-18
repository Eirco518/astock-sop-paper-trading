# astock-sop-paper-trading（A股虚拟盘 SOP）

一套自托管的 A 股**虚拟盘**系统与每日操作流程（SOP）：真实行情、真实规则（T+1、佣金、印花税、过户费）、虚拟资金。不接券商、不下真实单、不涉及真实资金。目的是用一个月以上的时间验证选股信号到底有没有边际优势，而不是每天赚钱。

> ⚠️ 本项目不是投资建议，不保证收益。回测和虚拟盘成绩不代表实盘。任何人把这套流程用于真实资金，风险自负。

**English summary:** A self-hosted A-share *paper-trading* system and daily SOP — real market data, real trading rules (T+1, commissions, stamp duty, transfer fees), virtual money only. No broker connection, no real orders, no real funds. The goal is to test over a month or more whether stock-screening signals have any real edge, not to make money every day. See [docs/SOP.md](docs/SOP.md) for the daily workflow, [docs/REINSTALL.md](docs/REINSTALL.md) to rebuild it on a new machine, and [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md) for the upstream projects it builds on. Not investment advice; paper results do not predict real trading.

## 这套系统解决什么问题

散户最容易亏钱的动作是：开盘追涨、盘中冲动、没有止损、频繁进出被费用吃掉。本 SOP 把一天拆成四个固定检查点，用脚本强制执行纪律，并把每笔决策的理由、价格、费用、盈亏全部记账，一个月后用数据说话：

| 时间（Asia/Shanghai） | 检查点 | 做什么 |
|---|---|---|
| 08:30 | preopen 盘前 | 看指数市况定仓位上限、候选池、持仓状态；只观察不买 |
| 09:45 | stopcheck 止损检查 | 持仓触发止损即虚拟卖出；开盘半小时禁止新买 |
| 14:46 | tail 尾盘决策 | 唯一买入窗口：候选过全部过滤才买，宁缺毋滥 |
| 15:10 | close 收盘估值 | 记录每日净值、累计收益率、持仓天数 |

脚本防漏设计：每个检查点幂等（重复运行不重复下单）；每次运行列出此前漏掉的检查点；漏掉的尾盘买入**绝不补记倒签**；实时价无效时不交易只告警。

## 系统组成

```
行情层    通达信协议 (injoyai/tdx) → astock-tdx sidecar (Go)
面板层    astock-paper (FastAPI): 指数/自选/K线/三组筛选器/尾盘存档/复盘/虚拟账户
参谋层    KHunter (改造版): 13 种形态策略选股 + 五维评分, 数据改走通达信
补充层    东财公开端点 (资金流/龙虎榜/北向成交额) + 巨潮公告, 盘后限流批量拉取
研究层    Qlib (微软): 因子/机器学习研究, 周末用, 不参与日常买卖
执行层    scripts/paper20k.py: 按 SOP 自动盯盘、虚拟下单、记账 (本仓库)
调度层    cron / 任务调度: 工作日四个检查点 + 期末总结
```

详细架构、数据流、端口、资源限额见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。
每日操作流程全文见 [docs/SOP.md](docs/SOP.md)。
在新机器上从零重装见 [docs/REINSTALL.md](docs/REINSTALL.md)。
用了谁的项目、借鉴了谁、哪些只是评估未采用，见 [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md)。
给 AI 助手看的执行须知见 [AGENTS.md](AGENTS.md)。

## 快速开始（只跑执行脚本）

前置：一台能 SSH 到面板所在机器的主机；面板 API 与 KHunter 已按 docs/REINSTALL.md 部署；Python 3.10+（脚本零第三方依赖）。

```bash
export PAPER_SSH_HOST=<面板机器的SSH别名>        # 默认 istoreos-vm
export PAPER_SSH_CONFIG=~/.ssh/config            # 可选
export PAPER_CAPITAL=20000                       # 原始虚拟资金
export PAPER_START=2026-12-14 PAPER_END=2027-01-13
export PAPER_LEDGER=./虚拟盘记录.md

python3 scripts/paper20k.py selftest   # 离线自测买卖/费用/T+1
python3 scripts/paper20k.py init       # 初始化台账
python3 scripts/paper20k.py checkpoint preopen
python3 scripts/paper20k.py checkpoint tail
python3 scripts/paper20k.py status
```

然后用 cron 或任何调度器在工作日 08:30 / 09:45 / 14:46 / 15:10 各跑一次对应检查点，并把输出发给自己。状态保存在脚本同目录 `state.json`（已 gitignore，不要提交）。

## 2 万元适配规则（与大资金 SOP 的区别）

- 最多同时持有 3 只，单票上限 6,000 元，单次买入约 5,000 元；
- 最低成交 3,000 元：佣金最低 5 元，小额交易费用率会被放大到 0.5%/笔；
- 股价过滤 3–60 元（100 股一手买得起且不占满仓位）；
- 止损 -5% 或跌破 MA20；+10% 止盈一半（不足 200 股则用 MA5 移动止盈）；
- 持有 5 个交易日涨幅 <2% 减仓退出，10 日无进展退出；
- 弱市（沪深300 ADX 空头）总仓位上限 30%，其余 80%；
- 执行价含 0.1% 滑点假设，费用按真实费率扣。

## 已知限制（诚实清单）

- 免费行情有延迟，成交价为快照价而非逐笔成交；
- KHunter 五维评分目前只覆盖少数股票，未覆盖的维度是中性/降级分，不代表"没问题"；
- 资金流全市场靠轮转覆盖（约 35 个交易日一圈），东财口径与 KHunter 阈值标定口径有偏差；
- 北向资金每日净流入官方已停披露（2024-08 起），只有成交额和前十大活跃股，本系统不造净流入；
- 公告事件层只覆盖自选+近期龙虎榜股，其余中性；
- Qlib 示例回测有水分（IC 约 0.012），只作研究参考；
- 形态策略未经充分验证前只小仓位，仙人指路单策略回测为负。

## 进展记录

- 2026-12-18（KHunter 修复）：停无效采集——内置 moneyflow 采集经 shim 读本地表、缺日逐日空转重试，新增 `moneyflow.collect_enabled=false` 开关（初始化/每日更新两入口检查，资金流由东财补充层盘后 cron 写入），容器 CPU 11.9%→0.01%。补板块数据——`scripts/fill_sector_flow.py` 用本地 K 线+板块映射聚合填 sector_fund_flow（413 板块）/industry_fund_flow（109 行业），口径 `period='amount_proxy_1d'`：main_net_flow=板块成交额代理（非净流入）、net_flow_rate=成分涨跌中位，分档净流为 NULL 不编造；shim sector_daily 改本地优先（sidecar 全量计算曾卡住批量评分）。评分覆盖——K 线增量到当日（5201 只）、全策略选股 51 只落 stock_selection_record、五维评分覆盖选股+自选共 92 只（技术分非零 51 只，技术分=策略命中权重），行业/板块/分数/排名回填选股记录；主页热门板块/热门行业/我的金股与面板 KHunter 板块均已显示真实数据。工作日盘后流水线：15:45 K线→板块→选股→评分，16:15 同步面板。脚本在 KHunter 容器内运行：`scripts/update_kline_today.py`、`scripts/run_select.py`、`scripts/save_select.py`、`scripts/score_and_backfill.py`。

- 2026-12-18（狩猎跟踪接入）：实查 KHunter 狩猎跟踪页调用 `/api/khunter/track` 读 `khunter` 表（非 `trading_plan`），盘后流水线只写选股记录故跟踪一直空；原生交易计划生成器只算不落库。新增 `scripts/gen_trading_plan.py`（容器内、评分后运行）：当日选股同步 `khunter` 表供跟踪算收益，评分 Top10 生成 `trading_plan`（买入区间/止损取 -5%·MA5·1ATR 最紧/止盈目标区间封顶 +6% 与压力位/持有 5 天，纯虚拟不下单，弱市低分如实标注），幂等同日先删后插，已接入工作日 15:45 盘后流水线。首批跟踪 51 条、计划 10 条，接口验证返回「跟踪成功」。

- 2026-12-18（KHunter 板块）：面板选股页新增第四板块「KHunter猎手选股」（`/api/screen/khunter`）。实查 KHunter 选股记录为 0 条、五维评分仅覆盖 4 只（评分日 2026-12-11），板块如实显示空状态原因与评分表，不编造选股；数据由 `scripts/sync_khunter.py` 只读同步 JSON（工作日盘后），有选股记录时自动切换为选股表。

- 2026-12-17（可转债模块）：东财在市转债清单 302 只落库（转股价/溢价率/评级/到期/强赎触发价，剩余规模 TDX 口径）；面板转债识别修复（沪11/深12市场、T+0、10张一手、无印花税/过户费、非清单拒绝、时段守卫）；历史溢价逐券抓取 887 只双低回测——面板费用假设下年化 +1.8%~3.8%、跑输等权基准 +6.8%、近三年转负，**只影子观察不进交易**，影子名单进盘前简报。详见 [docs/CB.md](docs/CB.md)。

- 2026-12-17（缺口补齐）：分时数据上线（sidecar `/minute`+面板 `/api/minute` 真 VWAP）；尾盘八条件日线回测完成——1,597 信号次日平均 -0.59%、三年全负，**负期望不进决策**，维持观察定性；风险定仓 `scripts/risk_sizing.py` 影子报告进盘前简报；面板执行守卫（交易时段校验+0.1% 滑点+60 秒盘中止损 watcher）；KHunter K 线增量更新、板块成交额代理标注非净流入；四层复盘归因模板与首份案例。详见 [docs/FRAMEWORK.md](docs/FRAMEWORK.md) 缺口清单更新。
- 2026-12-17：新增 [docs/FRAMEWORK.md](docs/FRAMEWORK.md)——市场→板块→个股→买点→仓位四层框架、尾盘八条件操作化定义与 12-16 实跑记录（50→6→1 只）、面板虚拟盘案例、8 项缺口清单（市场层数据、板块持续性、分时数据、尾盘条件回测、风险定仓、执行守卫等）。更新规则改为：SOP 有进展随时更新本仓库。
- 2026-12-14：首版发布。13 策略回测结论（系统只在明确多头开仓，金三角/多方炮优先，仙人指路降级）、2 万虚拟盘一月运行启动、尾盘存档收益刷新 bug 修复（15:05 前不采信当日占位 bar）。

## 许可证

本仓库原创文档与脚本为 MIT（见 LICENSE）。引用的第三方项目不在本仓库分发，各自遵循其上游许可证，见 docs/ATTRIBUTION.md。
