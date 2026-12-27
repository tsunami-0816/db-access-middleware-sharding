# 第 8 步 Bug 修复说明（db-access-middleware-sharding）

> 范围：本轮只修 P0/P1 与测试脚本断言缺口；后端业务代码未改。来源阶段=8 新发现的 P0/P1 为 0 条。实际落地修改 2 处：Q-017 对账断言强化（P2，第 7 步遗留，本轮 verified）与 1 条 P0 测试夹具的历史数据依赖修正。

## 1. Q-017（P2，第 7 步遗留 → 本轮 verified）

### 1.1 问题
`scripts/pipeline_drill.py` 原 PASS 判据只有 `lost == 0 and consumed_delta >= planned`：
- 只检查"消费数达标"，未断言实际落库行数；
- 第 7 步 L-06 实测出现 `consumed=213, lost=0` 但 `insertedRows=89`（批写缓冲未全部 flush）仍判 PASS 的假绿风险；
- 未检查重复行数，无法证明 100 条重复 event_id 没产生重复行。

### 1.2 修改点（`scripts/pipeline_drill.py`）
- 直连 MySQL 对 4 片统计由单一 `COUNT(*)` 改为 `SELECT COUNT(*), COUNT(DISTINCT event_id) ... WHERE event_id LIKE 'evt-{run_id}-%'`，汇总 `insertedRows`、`distinctEventIds`，计算 `duplicateRows = insertedRows - distinctEventIds`。
- 汇总 JSON 增加 `distinctEventIds`、`duplicateRows`、`expectedRows`、`expectedDuplicates`。
- PASS 判据强化为同时满足：
  - `db_query_ok == True`
  - `lost == 0 && consumed_delta >= planned`
  - `insertedRows == args.count`（本次 10000）
  - `distinctEventIds == args.count`
  - `duplicateRows == 0`
  - `inserted_delta == args.count`
  - `dlq_delta >= args.bad`
- 保留 `duplicateSkipped` 在输出中作观测值，不作为硬判据（首跑曾出现 58 的计数波动，已单独记 Q-019）。

### 1.3 影响分析
- 只影响 `scripts/pipeline_drill.py` 演练脚本的对账与退出码，不改后端、不改 Kafka/DB 数据路径、不改既有 API 契约。
- 正常消费链路：脚本本身只读 DB 计数 + 调用既有 `/api/pipeline/metrics` 与 `produce_events.py`，不新增写入。
- 对历史调用方：参数不变（`--count/--dup/--bad/--run-id/--total-timeout/--poll-interval`），仅输出字段增补，兼容原解析方式。

### 1.4 自测与回归
- 命令：`py -3.11 scripts/pipeline_drill.py --count 10000 --dup 100 --bad 5 --run-id step8er-1228023711 --total-timeout 600`
- 结果（2026-12-28 02:37，`08_测试/evidence/pipeline_10k_step8.log`）：
  `produced=10105, consumed=10105, inserted=10000, duplicateSkipped=100, dlq=5, insertedRows=10000, distinctEventIds=10000, duplicateRows=0, lost=0, elapsedSec=34.2`，`[drill] PASS`，退出码 0。
- 由此 C16/C17/C19 获得 10k 级实测证据，Q-017 状态改为 `verified`。

## 2. 测试缺陷修正：P0 DLQ 重放用例依赖历史数据

### 2.1 现象
`08_测试/qa-automation/testcases/l3_integration/test_middleware_integration.py::test_dlq_replay_valid_event_roundtrip` 原逻辑：
- 只清理 `bad-qa%` 的 PENDING 行，然后插入 1 条合法夹具；
- 断言全表 `SELECT COUNT(*) FROM t_dlq WHERE status='PENDING'` 必须 == 1、重放后 `remainingPending==0`。
- 10k 演练产生 5 条坏事件 DLQ + 前序运行累计，全表 PENDING 实为 11 条 → P0 首跑失败（1 failed, 33 passed）。这违反 prompt「用例独立、不依赖历史数据」硬规则，不是产品缺陷。

### 2.2 修改点
- 插入夹具前先记录历史 `pending_before`，把所有已有 `PENDING` 临时改为 `QA_HOLD`；
- 插入本用例合法夹具后断言当前 `PENDING == 1`，调用 `replay(max_items=1)`，断言 `replayed=1, failed=0, remainingPending=0`、落库 1 行、状态 REPLAYED；
- `finally` 清理本用例写入的 `t_order_{n}` 行与 `t_dlq` 夹具，并把 `status='QA_HOLD'` 恢复为 `'PENDING'`（不改历史数据）；
- evidence `dlq_replay_result.json` 增加 `historicalPendingParked` 字段记录挂起数量。

### 2.3 影响分析
- 仅改测试文件，不改产品代码/表结构；临时状态 `QA_HOLD` 仅在本用例执行期间存在，finally 必恢复；即使断言失败也会走 finally。
- 需要 DB 权限执行 `UPDATE t_dlq`，测试夹具已有直连 m1 `db_audit` 权限。
- 不影响其他用例：`QA_HOLD` 不会被 `/api/pipeline/metrics` 的 PENDING 计数或 replay 选中。

### 2.4 自测与回归
- P0 专项：`py -3.11 -m pytest -m p0 -q -o addopts="--alluredir=reports/allure-results-p0 --clean-alluredir"` → **34 passed, 13 deselected in 23.31s**，退出码 0（`evidence/pytest_p0_step8.log`）。
- 全量：`py -3.11 -m pytest -q` → **47 passed / 0 failed**，退出码 0（`evidence/pytest_full_step8.log`），Allure 重新生成 47 cases 100% 并通过截图确认（`evidence/allure_report.png`）。
- 夹具恢复复核：测试后 T_DLQ 历史 PENDING 已恢复，无 `QA_HOLD` 残留（由 finally 执行，后续 P0/全量两轮均通过间接验证）。

## 3. 明确未修的遗留项（均 P2 deferred，不阻塞第 8 步）

| ID | 简述 | 为什么本轮不修 |
|---|---|---|
| Q-018 | 压测偶发 500（ShardingSphere 路由目标串台，13/67,971，0.019%；10c 8 错、20c 2 错、50c 0 错、100c 3 错） | 根因未定位到具体并发共享点，涉及 ShardingSphere 5.4.1 内部路由；无数据错写/丢失、可重试；按 P2 高并发边界记 deferred，风险已披露 |
| Q-019 | 10k 演练首跑 `duplicateSkipped=58`（落库仍 0 重复行、10000 行），第二跑 100 | 幂等结果正确（duplicateRows=0、insertedRows=10000）；疑指标累加/快照竞态，待后续定位，不阻塞 |
| Q-020 | `/api/shadow/verify` 全量 diffRows=1000、checksumEqual=false | 由 7.5 重置后 shadow_db 空 + 种子直写绕过影子造成，非本轮新写同步逻辑；需后续重建影子基线 |
| Q-016 | 慢 SQL S-3 补索引未命中，−3.1% | 第 7 步已 deferred，索引选择性/优化器成本原因，需覆盖索引或改写，非第 8 步范围 |

## 4. 后端代码修改声明

本轮**未修改** `05_代码/backend/src/**` 下任何 Java 代码，也未重新打包 jar；Q-010~Q-015 等既有修复保持现状。上面两处修改均为测试/演练脚本（`scripts/pipeline_drill.py`、`08_测试/qa-automation/testcases/l3_integration/test_middleware_integration.py`），不改变既有接口契约、表结构与响应字段。