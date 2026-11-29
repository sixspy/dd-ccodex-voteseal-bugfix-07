# 修复册 · voteseal-bugfix-07

**案由**：委托过账只减源不加目标，源地址算力已减、目标地址算力未加，总算力蒸发。
**埋雷点**：`create_delegation` 注释掉目标 `voting_power` 加计；委托算力页把单边扣减当成已转交假绿。
**当班封存**：本修只消「委托漏加目标」，其余垂类行业 web3 治理链路不动。

## 一、点名夹具

`fixtures/dlg_dst_repro.json` —— **双边消缺复现夹具：起笔委托后目标算力未增加**。

| 项 | 值 |
| --- | --- |
| 委托边 | `0xDDD4` → `0xEEE5` |
| 数量 | 100 |
| 委托前 | 源 400 / 目标 200 / 合计 600 |
| 期望（修后） | 源 300 / 目标 300 / 合计 600，目标差额 0 |
| 复现（修前） | 源 300 / 目标 200 / 合计 500，目标差额 100 |

## 二、双边修锚（口径，两路不得混用）

- **甲路径（正式）**：源减与目标加必须**同事务双写**；缺目标加计则**整笔回滚**，委托正式**零增**，源算力零动。
- **乙路径（影子）**：委托可进影子区，正式目标算力零改，待**原子双写**升正。
- 本修只落**甲路径**；乙路径保留接口语义，不与甲混用，禁止折中双轨。

## 三、红测链（文件名互异，强制）

| 文件 | 角色 | 关键断言 |
| --- | --- | --- |
| `tests/bug_dlg_dst_red.py` | 失败测甲 | 委托正式在则目标加计必须在；缺目标加计整笔回滚、委托正式零增、总计不蒸发；夹具期望值复核；审计/时间线写清委托号与 `gap=0` |
| `tests/bug_dlg_dst_fake.py` | 失败测乙 | 委托算力页复核 `settled/verdict=bilateral_settled`、`assumed_single_side=0`；总览假灯异服务落点 `delegation_integrity`；投票快照页存在目标差额时判 `target_gap` 而非一致 |
| `tests/bug_dlg_dst_race.py` | 争用失败测 | 经 `scripts/duel_dlg_skip_dst` 双路并发抢「委托双边互斥」：只一路成交、败方 409 且只留痕、源/目标各只动一次、总计不蒸发；同账号并发亦须互斥（持锁人以请求为粒度） |

连跑器：`python scripts/run_bilateral_anchor.py`（三份齐过才收）。

## 四、落点（异服务，禁止单点救齐三红）

| 服务 | 改动 |
| --- | --- |
| `backend/db.py` | 委托双边证据列 `src_before/src_after/dst_before/dst_after/target_gap`；活跃委托边唯一索引 `ux_delegations_active_edge`；写库再加 `busy_timeout`，启动执行幂等 `_migrate` |
| `backend/power_svc.py` | `create_delegation` 同事务 `BEGIN IMMEDIATE` 双写；目标加计未命中 → `DelegationRejected` → 整笔回滚 409；回读核账；委托边互斥锁争用败方只留痕；输出 `target_gap / settled / verdict`；新增 `delegations/settlement` 复核接口与 `delegation_ledger / snapshot_integrity` 证据函数 |
| `backend/snapshots_svc.py` | 快照详情附 `power_integrity`（行差 + 委托目标差额），杜绝「已封存即一致」假绿 |
| `backend/dashboard_svc.py` | 总览附 `delegation_integrity`（异服务落点），单边不得置绿 |
| `backend/audit_svc.py` / `backend/history_svc.py` | 复用既有审计/时间线：委托留痕含委托号、源/目标差值、`gap` |

## 五、五页逐页议事

| 页 | 复核 |
| --- | --- |
| 议事会页 | 顶部「议事会委托算力复核」标双边一致 / 目标差额边数 |
| 委托算力页 | 委托记录新增「目标差额」「复核」列；`单边未加目标` 红标、`双边已结算` 绿标；成交通知打印源/目标前后值与差额 |
| 投票快照页 | 明细页头显示双边一致性证据（声明、行合计、行差、委托目标差额） |
| 时间线页 | 委托三态标签：双边结算 / 败方留痕 / 撤销回源 |
| 总览页 | 「委托算力双边状态」卡片：活跃边、单边未加、差额合计 |

## 六、交班（委托号与目标差额）

| 委托号 | 边 | 差额 | 结果 |
| --- | --- | --- | --- |
| `DLG-HANDOFF-OK` | `0xDDD4 → 0xEEE5`，100 | **0** | 源 400→300，目标 200→300，双边结算 |
| `DLG-HANDOFF-RB` | `0xAAA1 → 0xBBB2`，50 | **50** | 缺目标加计，整笔回滚：源零动、委托正式零增 |

## 七、本修边界（拒收项）

- 只核**双边算力差额**；不并入「撤销漏回源」「入队无锁」等其它链路。
- 不粘贴「入金漏权益」话术；不把本修双边句粘到冻会仍公示修。
- 不以改页角标动画应付；修复必须落在服务层证据与事务边界上。
- `revoke_delegation` 维持原状（撤销链不在本修范围，未改其行为）。
