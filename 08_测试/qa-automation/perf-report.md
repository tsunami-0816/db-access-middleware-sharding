# 性能测试报告（第 8 步 · db-access-middleware-sharding）

> 执行日期：2026-12-28 02:32:08–02:34:09（Asia/Shanghai）
> 被测服务：`http://127.0.0.1:8099`（本机 Docker 4×MySQL + Redis + Kafka + Spring Boot app 同机运行）
> 压测工具：`08_测试/qa-automation/jmeter/perf_benchmark.py`（Python 3.11 多线程 + requests）
> 目标接口：`POST /api/sql/execute`（三场景：单分片点查 / 跨片聚合 / 绑定表联查）
> 原始数据：`08_测试/evidence/perf_results.json`、`perf_results.csv`、`perf_benchmark.log`
> 工具降级边界：本机未安装 JMeter（`jmeter` 命令不可用）；按 prompt 8.5.2 的 HTTP/JSON 降级口径，用自研多线程客户端作主压测，**未做 JMeter 第二工具交叉复核**，不伪造 JMX 数据。

## 1. 压测方法

- 档位：并发 10 / 20 / 50 / 100，每档每场景持续 10 秒（共 12 组；其中并发 50 与 100 × 3 场景即基线 C23 要求的 6 组）。
- 场景：
  - `single_shard`：`SELECT id, order_no, amount FROM t_order WHERE user_id = ? LIMIT 5`（按 `user_id % 4` 路由到 1 片）
  - `cross_shard_count`：`SELECT COUNT(*) FROM t_order`（4 片全路由 + 内存归并）
  - `binding_join`：`t_order JOIN t_order_item` 绑定表联查，按 `o.user_id = ?` 路由单分片
- 限流口径：压测客户端在本地按 `TokenService` 同算法为每次请求签发**独立 operator**只读 token，避免单用户 20 cap / 10 rps 令牌桶成为人为瓶颈；因此本轮压测 `rateLimited=0` 只代表"多用户不限流口径"，**不代表限流器失效**。限流功能由 L2 `test_rate_limit_zero_false_positive_then_429` 覆盖（阈值内 0 误伤、超阈值收到 429 `RATE_429` 并写审计）。
- 统计：`total`=总请求数，`success`=HTTP 200 且业务 `code=0`，`otherErrors`=其他 4xx/5xx/超时，`qps_success=success/10s`，延迟取成功请求毫秒分位。

## 2. 实测结果（12 组）

| 并发 | 场景 | 总请求 | 成功 | 限流 | 其他错误 | 成功 QPS | 错误率 | P50(ms) | P95(ms) | P99(ms) | Max(ms) |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | single_shard | 4913 | 4907 | 0 | 6 | 489.37 | 0.12% | 19.73 | 27.36 | 33.74 | 54.39 |
| 10 | cross_shard_count | 5055 | 5055 | 0 | 0 | 504.70 | 0.00% | 19.26 | 26.31 | 30.66 | 42.94 |
| 10 | binding_join | 5488 | 5486 | 0 | 2 | 548.10 | 0.04% | 17.71 | 24.27 | 27.38 | 40.27 |
| 20 | single_shard | 6070 | 6069 | 0 | 1 | 605.35 | 0.02% | 32.05 | 47.41 | 55.52 | 71.54 |
| 20 | cross_shard_count | 5852 | 5852 | 0 | 0 | 582.82 | 0.00% | 33.25 | 48.75 | 56.41 | 75.59 |
| 20 | binding_join | 6013 | 6012 | 0 | 1 | 599.45 | 0.02% | 32.29 | 47.79 | 55.30 | 78.35 |
| **50** | **single_shard** | **6112** | **6112** | **0** | **0** | **606.81** | **0.00%** | **79.22** | **121.94** | **148.11** | **238.58** |
| **50** | **cross_shard_count** | **5910** | **5910** | **0** | **0** | **586.61** | **0.00%** | **81.93** | **126.65** | **149.60** | **220.51** |
| **50** | **binding_join** | **6098** | **6098** | **0** | **0** | **605.18** | **0.00%** | **79.43** | **122.07** | **145.08** | **191.89** |
| **100** | **single_shard** | **6142** | **6140** | **0** | **2** | **605.52** | **0.03%** | **158.80** | **250.39** | **302.06** | **408.15** |
| **100** | **cross_shard_count** | **5642** | **5642** | **0** | **0** | **555.82** | **0.00%** | **170.84** | **284.09** | **339.61** | **515.62** |
| **100** | **binding_join** | **5676** | **5675** | **0** | **1** | **558.30** | **0.02%** | **169.71** | **283.43** | **334.09** | **450.02** |

### C23 齐套核对（50/100 并发 × 3 场景 = 6 组）

| C23 场景组 | QPS | P50/P95/P99 | 错误率 | 限流次数 | 4 类指标 |
|---|---:|---|---:|---:|---|
| 50c single_shard | 606.81 | 79.22 / 121.94 / 148.11 ms | 0.00% | 0 | 4/4 |
| 50c cross_shard_count | 586.61 | 81.93 / 126.65 / 149.60 ms | 0.00% | 0 | 4/4 |
| 50c binding_join | 605.18 | 79.43 / 122.07 / 145.08 ms | 0.00% | 0 | 4/4 |
| 100c single_shard | 605.52 | 158.80 / 250.39 / 302.06 ms | 0.03% | 0 | 4/4 |
| 100c cross_shard_count | 555.82 | 170.84 / 284.09 / 339.61 ms | 0.00% | 0 | 4/4 |
| 100c binding_join | 558.30 | 169.71 / 283.43 / 334.09 ms | 0.02% | 0 | 4/4 |

**结论：C23 6/6 组齐全、24/24 指标齐全。** 但 10/20 并发 6 组共 10 个、100 并发 3 组共 3 个零星 500（50 并发 3 组 0 错），必须在风险中如实披露（见 §4）。

## 3. TPS 瓶颈分析

1. **拐点在哪里**：并发 10→20，成功 QPS 从约 490–548 提升到约 583–605；并发 20→50→100，QPS 基本持平在 **556–607**，拐点在 **20 并发附近**。
2. **拐点后 RT 是否线性上升、TPS 不涨**：是。P95 从 20 并发的 47–49 ms 升到 50 并发的 122–127 ms，再到 100 并发的 250–284 ms（近似线性抬升），但 QPS 不再增长（上限约 600 QPS）。这是典型的**固定吞吐上限 + 排队时延**曲线，而非后端计算随并发线性扩展。
3. **瓶颈大概率在**：
   - **数据库连接池 / 同步审计写库**：每个 `/api/sql/execute` 请求除业务 SQL 外，还在请求线程同步 `INSERT t_sql_audit`（写 `db_audit`，Hikari 独立池默认最大 8 连接）；业务侧 ShardingSphere 对每个物理 Bucket 的 Hikari 池 `maximum-pool-size=8`，20+ 并发后连接等待开始累积，RT 随并发线性上升。
   - **单机 Tomcat + ShardingSphere SQL 解析/路由/改写 CPU 开销**：本机同时跑 4 MySQL + Redis + Kafka + app，CPU 与内存共享，600 QPS 上限符合单机容量约束。
   - 不是外部 LLM/HTTP 调用（链路无外部依赖）。
4. **调优建议（具体配置项）**：
   - HikariCP：`dbam.db.pool.maximum-pool-size` 从 8 提到 16–32（需同步评估 4 MySQL `max_connections` 与内存）；缩短 `connection-timeout-ms` 并在池等待明显时告警。
   - 审计链路：把 `AuditService.record` 改为有界队列异步批量写 `t_sql_audit`（或按请求采样），避免同步写库占用请求 RT。
   - Tomcat：显式配置 `server.tomcat.threads.max`（当前默认 200）与 accept 队列，结合压测拐点决定是否需要扩线程；优先解决 DB 池/审计瓶颈再扩线程。
   - 高并发路由稳定性：先修复 §4 的 `StandardShardingStrategy` 路由目标串台（P2 deferred Q-018），再复测 100 并发错误率。
   - 压测口径：后续用多 operator 令牌池（避免每请求本地签发 token）并对齐 JMeter/LoadGen 双客户端交叉复核。

## 4. 高并发零星 500 分析（Q-018，P2 deferred）

- **现象**：12 组共 **67,971** 请求中出现 **13** 个 HTTP 500（总错误率 **0.019%**）；全部发生在 `single_shard` / `binding_join`，`cross_shard_count` 0 错；按档位：10 并发 8 错、20 并发 2 错、50 并发 0 错、100 并发 3 错，共 13 错。
- **日志证据**：`05_代码/logs/app.log`（2026-12-28 02:30:09–02:33:56）`[EXEC] 执行异常` WARN，异常为 `java.sql.SQLException: Routed target \`t_order_1\` does not exist, available targets are \`[ds_a, ds_b]\`` 或反向 `Routed target \`ds_a\` does not exist, available targets are \`[t_order_0, t_order_1]\``。
- **初步定位**：异常文案来自 ShardingSphere 5.4.1 `ShardingRouteAlgorithmException`，由 `StandardShardingStrategy.doSharding` 在"分片算法返回值不在 availableTargets"时抛出；配置中库级 `ds_inline`（返回 `ds_a/ds_b`）与表级 `t_order_inline`（返回 `t_order_0..3`）在并发下偶发**返回值/可用目标串台**。函数级单测通过；但 10/20/100 并发档均有偶发（50 并发 3 组为 0 错），根因尚未定位到具体并发共享点，本轮未改后端代码。
- **定级与处置**：出现概率 0.019%，集中在压测高请求速率场景（50 并发 3 组 0 错），无数据错写/丢失，重试可恢复；按 P2（高并发边界缺陷）记 `_问题台账.md` **deferred**，归属第 10 步复盘 / 后续版本修复；若业务要求 100 并发零错误，应升级为 P1 并先修此问题再放行。
- **诚实边界**：本轮未修 Q-018，压测错误率数字如实保留（0.03% / 0.02% / 0.00%），不抹成 0。

## 5. 交付清单

- 原始 JSON：`08_测试/evidence/perf_results.json`（12 组完整指标 + 元信息）
- CSV：`08_测试/evidence/perf_results.csv`
- 运行日志：`08_测试/evidence/perf_benchmark.log`
- 脚本：`08_测试/qa-automation/jmeter/perf_benchmark.py`、说明 `jmeter/README.md`
- 本报告：`08_测试/perf-report.md`（副本 `08_测试/qa-automation/perf-report.md`）