# 慢 SQL 优化报告（step7 · D-51 / D-52 / D-53）

> 数据来源：`07_联调/evidence/slow_sql_before.json`、`slow_sql_after.json`、`slow_sql_run_stdout.txt`（2026-12-27 11:01–11:03 实跑）。
> 脚本：`scripts/seed_slow_sql.py`（造数，D-51）、`scripts/slow_sql_opt.py`（EXPLAIN/耗时对比 + 补索引，D-52）；索引 DDL 见 `05_代码/docs/sql/indexes.sql`。

## 一、环境与造数

| 项 | 值 |
|---|---|
| 栈 | `devctl.py up --no-build` → 7/7 UP（55s）；测试完 `down` rc=0，数据卷保留 |
| 造数 | `py -3.11 scripts/seed_slow_sql.py --target 50000`，rc=0，耗时 5.9s |
| 造数结果 | ds_a.t_order_0 454→50,000（+49,546）；t_order_1 456→50,000（+49,544）；ds_b.t_order_2 455→50,000（+49,545）；t_order_3 465→50,000（+49,535） |
| 索引 DDL（4 片各 3 个 = 12 个） | `idx_created_at(created_at)`；`idx_status_amount(status, amount)`；`idx_created_user(created_at, user_id)` |
| 说明 | `slow_sql_opt.py` 直连 MySQL 测物理分表 `t_order_{0..3}`；慢 SQL 文本按逻辑表 `t_order` 书写，Q-015 修复后用 `re.sub(r"\bt_order\b", table, sql)` 改写为物理表名再 EXPLAIN/计时 |

## 二、优化前后对比（中位数 ms，4 片取均值）

| 编号 | 原 SQL | 优化前 EXPLAIN | 优化前耗时(均值) | 补的索引 | 优化后 EXPLAIN | 优化后耗时(均值) | 降幅 | 结论 |
|---|---|---|---|---|---|---|---|---|
| S-1 | `SELECT * FROM t_order WHERE created_at >= '2026-12-20 00:00:00' AND created_at < '2026-12-21 00:00:00'` | type=ALL，key=None，rows≈49,004–50,255，Extra=Using where | 39.2 ms（4 片 41.2 / 37.0 / 38.7 / 40.1） | `idx_created_at(created_at)` | type=range，key=idx_created_at，rows≈872–951，Extra=Using index condition | 30.6 ms（13.3 / 37.1 / 36.6 / 35.3） | **−21.9%** | 达标（扫描行数从 ~5 万降到 ~900，耗时受单次缓存波动影响） |
| S-2 | `SELECT id, order_no, amount FROM t_order WHERE status = 'PAID' ORDER BY amount DESC LIMIT 20` | type=ALL，key=None，`Using filesort` | 12.1 ms（11.9 / 12.5 / 12.2 / 11.8） | `idx_status_amount(status, amount)` | type=ref，key=idx_status_amount，rows≈24,502–25,127，Extra=Backward index scan（无 filesort） | 1.9 ms（1.8 / 2.2 / 1.8 / 1.6） | **−84.3%** | 达标（filesort 消除，改走覆盖索引倒序扫描） |
| S-3 | `SELECT user_id, SUM(amount) FROM t_order WHERE created_at >= '2026-12-01' GROUP BY user_id` | type=ALL，key=None，rows≈49,000–50,000，Extra=Using where; Using temporary | 342.4 ms（338.9 / 356.2 / 330.8 / 343.8） | `idx_created_user(created_at, user_id)` | **仍 type=ALL，key=None，Using where; Using temporary**（`idx_created_user` 未被优化器选用） | 331.7 ms（333.0 / 332.6 / 336.3 / 325.0） | **−3.1%** | 未达标/未命中，如实记录 → **Q-016（P2，deferred）** |

> 逐分片明细（type/key/rows/Extra/medianMs）见 `evidence/slow_sql_before.json` 与 `evidence/slow_sql_after.json` 的 `result.S-1/S-2/S-3.tables`。

## 三、S-3 未命中的原因与处置

- `created_at >= '2026-12-01'` 覆盖了约 90% 的行（数据集中在 12 月），优化器估算走二级索引回表成本高于全表扫描，选择 `ALL`；
- `GROUP BY user_id` 的列不是索引前缀（索引是 `(created_at, user_id)`），即使走索引仍需临时表聚合；
- 未伪造下降：按实测 −3.1% 记录为 **Q-016（P2）deferred**，归属第 10 步复盘 / 后续优化（可选方向：覆盖索引 `(created_at, user_id, amount)`、改写为先按用户聚合或按时间分片预聚合；本轮不做）。

## 四、证据索引

- `07_联调/evidence/slow_sql_run_stdout.txt` — 本次完整 stdout（before/after 两次 + 12 个 ADD INDEX OK）
- `07_联调/evidence/slow_sql_before.json` / `slow_sql_after.json` — 机器可读前后对比
- `07_联调/_报错档案.md` — Q-015 原始报错与修复验证
- `07_联调/联调修复说明.md` — Q-015 修复片段、影响分析、自测
