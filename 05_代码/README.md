# 数据库访问中间件 · 05_代码 说明（README）

> 项目：`db-access-middleware-sharding`（ShardingSphere-JDBC 5.4.1 + Spring Boot 3.2.10 + MySQL 8.0 ×4 + Redis 7 + Kafka 3.8.0 KRaft）
> 单机演示：真实 4 个 MySQL 实例（2 主 2 从，主从为**静态快照**不是 binlog 复制）、4 分片（`user_id % 4`）、读写分离、影子库同步与校验、SQL 治理（白名单 / RBAC / 令牌桶 / 审计 / 慢 SQL）、Oracle→MySQL 方言适配、Kafka 批量消费管道。

## 1. 目录结构

```
05_代码/
├─ backend/                 Spring Boot 3.2.10 后端（Maven，com.dbam）
│  ├─ src/main/java/com/dbam/{common,config,service,pipeline,app,web}
│  ├─ src/main/resources/{application.yml, application-{full,sharding,plain}.yml, logback-spring.xml, META-INF/services/...}
│  └─ src/test/java/com/dbam/**        56 条 JUnit 5 单测（方言 22 / 白名单 8 / RBAC 9 / 令牌桶 3 / 路由 5 / 管道 5 / 影子 2 / 脱敏 2）
├─ loadgen/LoadGen.java     压测小工具（3 场景 × 2 并发，输出 JSON）
├─ docker-compose.yml       4 MySQL（3311–3314）+ Redis（6382），mem_limit + 卷 + healthcheck
├─ .env.example.template    环境变量模板（复制为 .env 后填值；.env 不提交）
├─ docs/                    设计文档 / 预研笔记 / openapi.yaml（13 路径）/ 后端开发实现文档
└─ logs/                    运行日志（app.log，logback 10MB×5 滚动）
```

项目脚本在 `../scripts/`：`devctl.py · init_db.py · seed_orders.py · shard_stats.py · kafka-start.py · produce_events.py · pipeline_drill.py · seed_slow_sql.py · slow_sql_opt.py · smoke.py`

## 2. 一键启动（`devctl.py`）

```powershell
# 0) 首次：复制环境变量模板并填值
copy 05_代码\.env.example.template 05_代码\.env

# 1) 建库建表 + 灌静态快照种子（幂等）
py -3.11 scripts\init_db.py --seed both

# 2) 一键起 7 组件（mysql_m0/m1/s0/s1 + redis + kafka + app）
py -3.11 scripts\devctl.py up
py -3.11 scripts\devctl.py status
py -3.11 scripts\devctl.py logs --tail 80
py -3.11 scripts\devctl.py down          # 只 stop，不动数据卷（清数据 = down -v，需用户确认）

# 3) 冒烟（20 条断言）
py -3.11 scripts\smoke.py
```

后端也可手动起：`cd 05_代码\backend && mvn -o -B package -DskipTests && java -Xmx256m -jar target\dbam-app.jar`（环境变量见 `.env`：`DBAM_DB_PASSWORD` / `DBAM_TOKEN_SECRET` / `DBAM_DB_PORTS.*` 等）。
内存约束：本机 16GB，实测可用 ~2.2GB；`devctl.py up` 起全栈约需 ~660MB（4 MySQL ~162MB/个 + redis 5MB + kafka ~256MB JVM + app ~256MB JVM）。可用内存不足时先 `devctl.py down` 或改用 `--spring.profiles.active=sharding|plain`。

## 3. 端口表

| 组件 | 端口 | 说明 |
|---|---|---|
| 后端 app | 8099 | HTTP API（`127.0.0.1:8099`），`/actuator/health`、`/actuator/metrics` |
| MySQL m0 | 3311 | ds_a 主（分片 0/1：t_order_0/1、t_order_item_0/1） |
| MySQL m1 | 3312 | ds_b 主（分片 2/3）+ db_audit（t_sql_audit / t_slow_sql / t_dlq） |
| MySQL s0 | 3313 | ds_a 从（静态快照，读路由用） |
| MySQL s1 | 3314 | ds_b 从（静态快照）+ shadow_db（影子库 t_order_0..3） |
| Redis | 6382 | 令牌桶 `rl:{operator}`、注入开关 `dbam:inject:*` |
| Kafka | 9092 / 9093 | KRaft 单节点：PLAINTEXT 9092、CONTROLLER 9093；topic `order_events` / `order_events.DLT` |

不占用：3307 / 6379 / 3308 / 5672 / 9000-9001 / 6333-6334（本机其它项目容器）。

## 4. 六个模块的验证步骤（对照 C 编号）

| 模块 | 链路 | 验证命令 / 接口 | 证据 |
|---|---|---|---|
| L1 分片路由 | C01–C04 | `devctl.py up` → `GET /api/meta/tables|shards|routes`；`POST /api/sql/execute {sql:"SELECT ... WHERE user_id = ?", params:[4001]}` 看 `hitShards:["ds_a.t_order_1"]`；`SELECT COUNT(*) FROM t_order` 看 4 片；`seed_orders.py --total 1000` + `shard_stats.py` | `06_冒烟/evidence/*` |
| L2 读写分离 + 影子库 | C05–C07 | 读 100 次 + 写 50 次后看 `/api/meta/routes` 的 `rwStats`；`/* HINT: master */ SELECT ...` 看 `readMasterHint+1`；`POST /api/admin/inject/delay {readDelayMs:1000}` → 读 `elapsedMs>=1000`；`{readTimeoutMs:5000}` + `{timeoutMs:800}` → `degraded:true, degradedReason:READ_TIMEOUT_FALLBACK_MASTER`；`GET /api/shadow/verify` → `{diffRows:0, checksumEqual:true}` | `06_冒烟/evidence/` |
| L3 SQL 入口治理 | C08–C13 | `POST /api/auth/token` 取 read/write/admin → `POST /api/sql/execute`（读写/越权/DDL/无 WHERE/非白名单/多语句）→ `GET /api/audit/logs` 看审计；连发 60 次看 429 `RATE_429`；`tokenBucket` Redis key `rl:{operator}` | `06_冒烟/evidence/smoke_result.json` |
| L4 方言适配 | C14–C15 | `POST /api/dialect/translate {sql}`（NVL+ROWNUM / TO_DATE / || / SYSDATE / CONNECT BY 拒绝）；或 `POST /api/sql/execute {dialect:"oracle"}` | `mvn -o -B test -Dtest=DialectAdapterTest` 22/22 |
| L5 数据管道 | C16–C20 | `kafka-start.py start` → `produce_events.py --count 100 --dup 5 --bad 2` → `GET /api/pipeline/metrics`；`pipeline_drill.py --count 10000 --dup 100 --bad 5`；`POST /api/pipeline/dlq/replay {max:0}`；`logs/app.log` grep `[FLUSH]` / `[BACKPRESSURE]` | `06_冒烟/evidence/pipeline_*.json` |
| L6 慢 SQL + 连接池 | C21–C22 | `seed_slow_sql.py --target 50000` → `slow_sql_opt.py --measure` → `slow_sql_opt.py --add-indexes --measure`；`GET /api/slow-sql?minMs=100` | `06_冒烟/evidence/slow_sql_opt_*.json` |
| L7 压测 / 文档 | C23, C26 | `java 05_代码/loadgen/LoadGen.java --scenario s1 --concurrency 50 --duration 60` | 第 8 步 |
| L8 工程基线 | C24–C25 | `cd 05_代码/backend && mvn -o -B test`（56 条）；`devctl.py up` → `smoke.py`；3 profile：`--spring.profiles.active=full|sharding|plain` | `06_冒烟/evidence/mvn_test.txt` |

### 占位符与 profile

- `full`（默认）：ShardingSphere 分片 + 读写分离（ds_a: m0 写 / s0 读；ds_b: m1 写 / s1 读）+ 可选 `!SHADOW`（`DBAM_SHADOW_RULE_ENABLED=true` 时装配影子规则；默认 false，P2-4 键名待运行时验证）。
- `sharding`：仅分片（ds_a=m0、ds_b=m1 直连）。
- `plain`：R1 降级，不用 ShardingSphere，直连 m0 单库（`/api/meta/tables` 仍返回静态表结构，写/读都落 ds_a.t_order_0/1 会失败于跨片查询，属降级边界）。
- 环境变量（`.env.example.template` 全量）：`DBAM_DB_PASSWORD`、`DBAM_TOKEN_SECRET`（**无默认值，必须设置**）、`DBAM_DB_AUDIT_PORT`、`DBAM_DB_M0_PORT..S1_PORT`、`DBAM_REDIS_HOST/PORT`、`DBAM_KAFKA_BOOTSTRAP`、`DBAM_SHADOW_RULE_ENABLED`、`DBAM_TOKEN_SECRET`。

## 5. 单机边界（诚实声明，非生产）

1. **主从是静态快照**：`init_db.py --seed both` 把同一份种子同时写主库与从库，**不是 binlog 实时复制**；写请求只写主库（m0/m1），从库（s0/s1）不会随写变化 —— 所以「写完立刻按 user_id 读」可能读到旧值/空（读落 s0/s1）。需要读己之写时用 `/* HINT: master */` 走主库；影子库同步/校验直连 m0/m1 与 s1:shadow_db，不经过从库。
2. **影子规则（!SHADOW）默认关闭**：`dbam.shadow.rule-enabled=false`（环境变量 `DBAM_SHADOW_RULE_ENABLED=true` 才装配）；C07 的一致性由 `ShadowSyncService`（写后同线程写 shadow_db）+ `ShadowVerifier`（逐片 COUNT+CRC32 比对）保证。
3. **单机、无集群**：所有组件跑在本机（Docker Desktop + 本机 JVM），无主从切换、无跨机房、无 K8s。
4. **Kafka 单节点 KRaft**（broker+controller 同进程，`offsets.topic.replication.factor=1`），仅供演示批量消费/幂等/DLT/背压。
5. **内存**：16GB 机器实测可用 ~2.2GB，`docker-compose.yml` 已限 `mem_limit`（MySQL 384m×4、redis 128m）、关 performance_schema、innodb_buffer_pool 64M；启动全栈前建议先停其它占内存服务。
6. **无前端**：本项目定位为后端中间件 + 观测接口，无 UI；`05_代码/frontend/` 不使用。

## 6. 生产待补项（演示版明确不做）

- 真正的 MySQL 主从复制（binlog/GTID）与读写延迟监控；从库故障自动摘除。
- 令牌桶/注入开关依赖单机 Redis（无哨兵/集群）；限流维度只到 operator。
- 审计表无归档/TTL、慢 SQL 无采样限流；审计写入为同步单条 INSERT。
- 方言适配为规则层（ROWTYPE 保守拒绝），不覆盖全部 Oracle 语法；不连真实 Oracle。
- 影子同步为同线程同步执行（会加写延迟），生产应改异步/事务消息并做失败重放。
- 无认证体系对接（token 为本机 HMAC 自签，签发接口仅 127.0.0.1）；无 TLS、无 WAF 级防护。
- 单机部署：无 K8s/多副本/限流熔断网关；压测仅同机短时（60s，warmup 10s），非 JMeter。

## 7. 压测口径（D-54 / D-55，T-24，第 8 步填实测）

| 场景 | 说明 | 并发 | 指标 |
|---|---|---|---|
| s1 | 单分片点查（SELECT by user_id） | 50 / 100 | QPS、P50/P95/P99、错误率、限流次数 |
| s2 | 跨片聚合（COUNT/SUM 全路由） | 50 / 100 | 同上 |
| s3 | 写 + 影子同步（INSERT） | 50 / 100 | 同上 |

（同机、非 JMeter、60s、warmup 10s、3 次取中位数；实测数据在第 8 步写入 `07_压测/压测汇总表.md`）