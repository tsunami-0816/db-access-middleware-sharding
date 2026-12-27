# 第 5.5 步 独立代码 Review 报告

- reviewer 上下文：新对话评审员（未参与 5A/5B 编写）
结论：🔴 需返工

- 审查范围：`05_代码/backend`（8 测试类 + 50 个主类，静态全读）、`05_代码/backend/src/main/resources/application*.yml` + `logback-spring.xml`、`05_代码/docker-compose.yml`、`05_代码/.env.example.template`、`05_代码/docs/{openapi.yaml,后端开发实现文档.md}`、`projects/db-access-middleware-sharding/scripts/`（10 个脚本全读）、`_设计实施映射表.md`（66 行，重点复核全部 39 条 `✅` 行）、`06_冒烟/evidence/`（仅作对照，不当作结论依据）。5B 前端不适用（internal-tool 纯后端，无前端产物，本轮不审 UI）。
- approved_commit：N/A（无独立 git 仓库；工作流仓库 HEAD 7f41801，本项目目录 untracked，基线=派卡快照）
- 代码冻结点：`05_代码/backend/target/dbam-app.jar`（109,217,944 B，2026-12-26 06:12:03，`Get-Item` 实查一致）及其对应源码；《代码冻结声明》位置：`05_代码/docs/后端开发实现文档.md` §7.5（L157–L159）
- 映射表复核：复核 39 条 `✅` 行（含输入包 §三列出的 37 条）全部逐行对源码核实；**降级 4 行**（D-22 / D-32 / D-34 / D-35 → `⚠️已实现未验证`）；另修正 3 行证据措辞（D-02 / D-11 / D-18，状态维持 `✅`）；`⚠️`/`❌` 行（24+3）属第 6–8 步口径，不算造假，未改状态。

## 复跑记录（本评审员亲跑，非引用 5A 自评）

| 命令 | 环境 | rc | 输出摘要 |
|---|---|---|---|
| `mvn -o -B test`（cwd=`05_代码/backend`） | `JAVA_HOME=D:\java\jdk-17`；`MAVEN_OPTS=-Xmx320m -XX:+UseSerialGC` | 0 | `Tests run: 56, Failures: 0, Errors: 0, Skipped: 0`；BUILD SUCCESS（SqlDigest 2 / Pipeline 5 / DialectAdapter 22 / Rbac 9 / ShadowVerifier 2 / SqlGuard 8 / SqlRoute 5 / TokenBucket 3） |
| `py -3.11 -X utf8 scripts\design_impl_check.py projects/db-access-middleware-sharding --stage 4` | 工作流目录 | 0 | 66 条全部「⏳ 归后续阶段」→ 结构未被改坏 |
| `py -3.11 -X utf8 scripts\design_impl_check.py projects/db-access-middleware-sharding`（默认 stage 10） | 同上 | 1 | 降级后：✅ 35 / ⚠️ 28 / ❌ 3（stage 10 口径不通过属预期，第 6–8 步前不看） |
| `py -3.11 -X utf8 scripts\security_scan_secrets.py projects/db-access-middleware-sharding --sast` | 同上 | 0 | 「生产代码未发现硬编码密钥或敏感信息」+「SAST 62 个源文件 / 6 条规则未发现已知代码级风险模式」 |
| Java 探针（`java -cp target/classes;jsqlparser-4.9.jar Probe.java`，探针源码在系统 TEMP，不落项目） | JDK17 | 0 | 见第一层 P1-1 与 D-32/D-34/D-35 复现输出原文 |

## 第一层 需求正确性

| 编号 | 核实方式（文件:行号 / 命令） | 结论 |
|---|---|---|
| P1-1 白名单闸门 DDL 伪装绕过 | 代码 `service/SqlGuardService.java:36`（`DDL_WORDS` 用 `^` 锚定）、`:97-101`（解析成功但非 S/I/U/D 时仅靠 `^` 正则判 DDL，否则落 `OTHER`）、`:117-119`；`service/RbacService.java:21-22`（admin 对 `OTHER` 放行）。探针输出：`/* c */ DROP TABLE t_order -> type=OTHER tables=[t_order] check=PASS`；`-- c\nDROP TABLE t_order -> type=OTHER tables=[t_order] check=PASS`；对照 `DROP TABLE t_order -> type=DDL check=REJECT SQL_403_DDL` | **P1**：带注释前缀的 DDL 绕过闸门，admin 角色的 token 可经 `POST /api/sql/execute` 下推 DDL（`SqlExecuteAppService.java:145-153` 顺序 guard→rbac→runOnce），违反 04 §3「admin 仍不经 execute 执行 DDL（403）」与 D-22 异常分支「DDL 伪装（大写/注释/换行）→按解析结果拒」。`read`/`write` 因 `OTHER` 被 RBAC 拒暂不触发。D-22 已降级 ⚠️ |
| P1-2 管道写失败后 ack 残留 → 丢消息 | `pipeline/BatchAggregator.java:111-112`（先 `buffer.clear()`）、`:118-123`（写库失败只记 failed+日志并 `return 0`，**未清 `pendingAcks`、无重试**）、`:128-135`（下次成功 flush 把 `pendingAcks` 全部 ack） | **P1**：失败批次的 offset 会被下一批成功 flush 一并提交，Kafka 不再重投 → 该批事件丢失；且 D-44「写失败本地重试 3 次→DLT+t_dlq」在写路径未实现（`OrderEventConsumer.java:62-71` 只对反序列化重试）。D-41/D-44 仍 ⚠️（未虚标 ✅） |
| D-01 compose 5 容器 | `05_代码/docker-compose.yml:4-93`：4×MySQL(3311–3314)+redis(6382)，`mem_limit/memswap_limit`、命名卷、healthcheck 全在 | ✅ 名副其实（未重跑 docker，静态核对） |
| D-02 init_db 幂等建表 | `scripts/init_db.py:137-190`（`IF NOT EXISTS`；m0/s0: ds_a.t_order_0/1+t_order_item_0/1；m1/s1: ds_b.2/3；db_audit 3 表；shadow_db 8 表）。注：实现落点列写的 `05_代码/backend/src/main/resources/db/init/*.sql` **不存在**，DDL 内嵌在脚本常量里（已改证据列注明） | ✅（证据列已修正说明） |
| D-03 分片配置 | `config/ShardingDataSourceConfig.java:164-198`：actual-data-nodes、`user_id % 4` INLINE、`ds_inline` 库级策略、SNOWFLAKE、binding-tables；`application-full.yml` 仅 `dbam.mode: full`（`@Value` 默认 full） | ✅ |
| D-04 单分片点查 | `service/SqlRouteService.java:25-58,60-74`；smoke_result.json `execute_single_shard_select hit=['ds_a.t_order_1']`（4001%4=1，与种子 user_id 一致） | ✅ |
| D-05 跨片归并 | `SqlRouteService.java:47-52`（无分片键→4 片）；smoke `execute_cross_shard_count rows=[[1000]]`（250×4） | ✅ |
| D-08 路由表 | `config/DbamSqlExecutionHook.java:16-21` + `META-INF/services/...SQLExecutionHook`；`MetaService.java:84-97`（6 条规则+rwStats） | ✅ |
| D-09/D-10 读写分离 + HINT | `ShardingDataSourceConfig.java:200-207`（ds_a=m0/s0、ds_b=m1/s1、ROUND_ROBIN）；`SqlExecuteAppService.java:51,159,293-298,341-345`（HINT 正则 + `HintManager.setWriteRouteOnly()` + finally close） | ✅ |
| D-11 rwStats | `RouteStatsCollector.java:20-38` 四计数；计数点 `SqlExecuteAppService.java:187,195,197,199,211`。**偏差**：计数由应用服务按 SQL 类型/HINT/降级分支累加，Hook 只写 `PoolWaitContext.usedDataSources`、未被 rwStats 消费（与 D-11 描述「按 Hook 数据源判定」不符，见第二层 P2-4，证据列已注明） | ✅（证据列已注明偏差） |
| D-15 ShadowVerifier | `ShadowVerifier.java:22-73`（逐片 COUNT+SUM(CRC32)、maxDelayMs）；smoke `shadow_verify_api tables=4 diffRows=1003 eq=False`——smoke 只证明了接口与字段，`checksumEqual=true` 正向分支尚未被任何实跑证明（shadow_db 未灌种子） | ✅（正向相等分支留第 7 步，见第三层） |
| D-17/D-65 健康接口 | `HealthController.java:59-120,122-200`（4 MySQL SELECT 1 + Redis PING + Kafka describeCluster + app uptime）；smoke `health_200_UP` 7 组件 / `datasources ok=6/6` | ✅ |
| D-18 从库静态快照 | `init_db.py:214-229`（m0/s0 同批、m1/s1 同批同一份种子）。**数字更正**：每实例 500 行/表（250 行/片），4 实例合计 2000；脚本 L256 打印「每个实例 {n} 行」为口径笔误，evidence/init_db.txt 与映射表随之写错（证据列已更正） | ✅（证据列已更正） |
| D-19 execute 主接口 | `web/SqlController.java:28-34`；`SqlExecuteAppService.java:106-290`；smoke `execute_resp_5_fields` 9 字段 | ✅ |
| D-20 统一响应/traceId | `ApiResponse.java:20-26`、`TraceIdFilter.java:27-37`、`GlobalExceptionHandler.java:25-51`；smoke `trace_header_present` | ✅ |
| D-21 JSqlParser 解析 | `SqlGuardService.java:54-112`；SqlGuardServiceTest 8/8 亲跑通过。边界「注释包裹的 DDL」不成立（同 P1-1） | ✅（主链路；边界问题见 P1-1） |
| D-22 白名单 5 闸 | 裸 DDL/无 WHERE/非白名单/多语句/SELECT* 无 LIMIT 均有测试（`SqlGuardServiceTest.java:20-71`）；但 DDL 伪装（注释前缀）复现绕过（P1-1） | **降级 ⚠️**（原 ✅） |
| D-23 RBAC | `TokenService.java:51-83`（HMAC-SHA256、恒时比对、过期）、`AuthInterceptor.java:32-61`（默认 admin、@PublicEndpoint/RequireRole）、`RbacService.java:16-52`；smoke 401/403 多例 | ✅ |
| D-24 token 签发 | `AuthController.java:33-69`（仅 127.0.0.1/::1、secret 恒时比对）；smoke `token_issue_three_roles` | ✅（P2：`TokenService.java:44` 只封顶 86400、未夹下限 60，与「[60,86400] 夹逼」有差距） |
| D-26 审计落表 | `AuditService.java:45-70`（写失败只记 ERROR）、`SqlDigest.java:16-23`（字面量→?、截 512）；限流也写审计（`RateLimitInterceptor.java:42-51`） | ✅ |
| D-27 audit/logs | `AuditController.java:21-29`、`AuditService.java:73-131`（size 夹到 100）；smoke 200/403 | ✅（P2：from/to 非法时间未做 400 校验，直接下推 SQL 比较，见第二层） |
| D-28 meta 3 接口 | `MetaController.java:23-36`、`MetaService.java:41-97`；smoke 三接口全 200 | ✅ |
| D-31 错误码 18 码 | `ErrorCode.java:5-22` 共 18 条 + `GlobalExceptionHandler.java:25-51` 映射；smoke 覆盖 401/403/400 多码 | ✅ |
| D-32 方言 ROWNUM | `DialectAdapter.java:23,76-94`；单测 3 条通过。探针：`SELECT id FROM t_order WHERE ROWNUM <= ?` → `unsupported=false translated=原样 rules=[]`（绑定变量不匹配 `\d+`，既不转 LIMIT ? 也不拒绝，残留 ROWNUM 交 MySQL 必报错）；子查询多层 ROWNUM 也未按「只改最外层+WARN」处理 | **降级 ⚠️**（原 ✅） |
| D-33 方言 NVL | `DialectAdapter.java:24,96-99`（`\bNVL\s*\(` 不误伤 `my_nvl_col`，嵌套替换成立）；单测 3 条通过 | ✅ |
| D-34 方言 DATE 精度 | `DialectAdapter.java:25-27,101-118`；单测 3 条通过。探针：`SELECT TO_DATE('2026-01-01','yyyy-mm-dd','x') ...` → `unsupported=false translated=原样 rules=[]`（三参数未拒绝、原样透传）；且格式串被忽略（非 yyyy-mm-dd 也会被硬改成 `DATE '...'`），与「格式串非 yyyy-mm-dd→拒绝或原样并 WARN；TO_DATE 三参数→拒绝」两条边界均不符 | **降级 ⚠️**（原 ✅） |
| D-35 方言 `‖`/`||` | `DialectAdapter.java:29,120-131`；单测 3 条通过（仅双操作数 + 字面量内不动）。探针：`SELECT a || b || c FROM t_order` → `SELECT CONCAT(a, b) || c FROM t_order`（PIPE 正则不匹配已包裹的 `CONCAT(...)`，多段串联未产出 `CONCAT(CONCAT(a,b),c)`，残留 `||`；且规则只认 ASCII `||`，不认 D-35 文字里的 U+2016 `‖`） | **降级 ⚠️**（原 ✅） |
| D-36 方言 SYSDATE | `DialectAdapter.java:28,132-137`（先掩码字面量再替换，别名天然保留，多次出现全替）；单测 2 条通过 | ✅ |
| D-37 无法转换拒绝 | `DialectAdapter.java:31-41,67-73,139-146`（9 条特征、前后两次终扫、拒绝时清空 appliedRules）+ `DialectController.java:42-46`；smoke `dialect_reject_unsupported` | ✅ |
| D-38 方言单测 | `DialectAdapterTest.java` 22 个 @Test；亲跑 22/22 通过，逐条断言 `translated == 期望` | ✅ |
| D-39 kafka-start | `kafka-start.py:49-50,137-170`（java 主类直调绕 cmd 8191、KRaft 配置、建 2 topic）；回归证据为 5A 留档（本轮禁起服务，未复跑） | ✅ |
| D-46 管道指标 | `PipelineMetricsRegistry.java:128-141`（10 字段，含 4 必含项）；`PipelineController.java:28-31`；smoke `pipeline_metrics_4_keys` | ✅ |
| D-48/D-49 慢 SQL | `SlowSqlRecorder.java:38-58`（>100ms 落表）、`:60-91`（minMs 过滤+分页）；`SlowSqlController.java:21-27`；smoke `slow_sql_api 200` | ✅ |
| D-59 devctl | `devctl.py:202-256`（up/down/status/logs、幂等、compose 只 stop 不 down -v、内存不写死）；`app.log` 有真实启动日志佐证 | ✅ |
| D-60 env/profiles | `.env.example.template` 与 `application.yml` 的 `${DBAM_*}` 占位逐项对照齐；三 profile yml 存在。**偏差**：`application.yml:69-75` 把 SQL 护栏配在 `dbam.sql.*`，而 `SqlExecuteAppService.java:75-80` 读 `dbam.token.max-sql-length/max-params/max-rows-*/timeout-*` → yml 这些键全部失效，被 `@Value` 默认值（恰好同值）掩盖（P2-1） | ✅（配置漂移记 P2） |
| D-61 logback | `logback-spring.xml:4-24`（控制台+滚动文件+MDC traceId）；`05_代码/logs/app.log` 首行即含 `[traceId=-]` 格式 | ✅（P2：日志目录为相对路径，cwd=backend 启动时另写了一份 `05_代码/backend/05_代码/logs/app.log`） |
| D-62 自动化测试 ≥49 | 亲跑 `mvn -o -B test`：56/56，Failures 0 / Errors 0 / Skipped 0 | ✅ |
| D-64 smoke | `smoke.py:85-181` 26 条断言打的是业务字段（code/hitShards/rowCount/status/components/total）；`evidence/smoke_result.json` 26/26 | ✅（本轮禁起栈未复跑，按脚本内容+留档 JSON 对照） |

## 第二层 系统一致性

| 检查项 | 证据 | 结论 |
|---|---|---|
| 前后端字段/契约 | 无前端（5B 不适用）；13 条契约路径与 `后端开发实现文档.md` §2 表 + 控制器 `@RequestMapping/@GetMapping/@PostMapping` 逐条对齐；`/api/health/datasources` 为补充路径（有文档说明） | 通过 |
| 错误语义一致性 | `ErrorCode.java` 18 码与 `GlobalExceptionHandler.java:25-51`、`RateLimitInterceptor.java:52`、`SqlExecuteAppService.java:123-280` 一致；`DialectController.java:42-46` 拒绝时 HTTP 仍 200、body.code 为 `SQL_400_DIALECT_UNSUPPORTED`（与 smoke 断言口径一致，属既定契约） | 通过（P3：方言拒绝用 200 外壳，和 execute 的 400 风格不统一，后续可接受） |
| 权限矩阵落地 | 04 §3 三角色对照：`@RequireRole` 标注逐一核对（SqlController read、MetaController read、DialectController read、Audit/Admin/Shadow/Pipeline/SlowSql admin、Health 公开）均靠 `AuthInterceptor.java:43-60` 服务端判 | 除 P1-1（DDL 伪装对 admin 放行）外通过 |
| P2-1 配置键漂移 | `application.yml:69-75`（`dbam.sql.*`）vs `SqlExecuteAppService.java:75-80`（`dbam.token.*`）；改 yml 不生效 | P2（不改行为但配置形同虚设，易误导后续调参） |
| P2-2 文档与代码落点漂移 | `后端开发实现文档.md` §2 第 12 行 / §4 写 `/api/slow-sql` 走 `AuditService.querySlowSql`，实际是 `SlowSqlController.java:26 → SlowSqlRecorder.query`；§4 写「DbamSqlExecutionHook → RouteStatsCollector」实际 rwStats 由 `SqlExecuteAppService` 分支累加（`RouteStatsCollector.java:10-11` 注释与实现一致，Hook 结果未被消费） | P2 |
| P2-3 残留/错位文件 | `05_代码/backend/pom.xml.bak_0512`（备份文件留在交付树）；`05_代码/backend/05_代码/logs/app.log` 与 `05_代码/logs/app.log` 内容完全相同（各 430KB，logback `LOG_DIR` 相对路径随 cwd 漂移）；`D:\lg\dbam-kafka` 与 `_tmp/kafka` 各有一份解压的 Kafka | P2（交付整洁度） |
| P2-5 输入校验缺口（与映射「异常分支」列的偏差，均未标假 ✅） | `TokenService.java:44` ttlSec 无下限 60；`AuditService.java:86-93` from/to 非法时间未 400；`InjectConfigService.java:65,72` 负值按取消处理而非 400（D-12 为 ⚠️）；`SqlExecuteAppService.java:390-391` maxRows>500 抛 `SQL_403_ROW_LIMIT` 而非夹到 500、`<1` 抛 400 而非用默认（D-30 为 ⚠️，与映射边界描述不同） | P2（建议第 6 步按实测口径统一） |
| P2-6 脚本路径口径 | `produce_events.py:24-25` 硬编码 `PROJ/_tmp/kafka/...`，而 `kafka-start.py:28-30` 在路径>48字符时解压到 `D:\dbam-kafka`（本项目路径 68 字符）；当前因 `_tmp/kafka` 恰有一份旧解压可用，干净环境下生产脚本会找不到 console producer | P2（第 6 步实跑管道前建议统一取目录） |
| 密钥与环境变量 | 源码无硬编码凭据（SAST rc=0 亲跑；`pom.xml`/yml 中口令/密钥全部 `${DBAM_*}` 占位）；`init_db.py`/`seed_orders.py` 等的默认口令 fallback 属本地演示脚本（`dbam_pass_2026`），且真实值从 `05_代码/.env` 读 | 通过（P3：脚本默认口令建议去掉，仅留 env） |

## 第三层 回归

| 受影响模块 | 验证方式 | 结论 |
|---|---|---|
| 全量单测回归 | 亲跑 `mvn -o -B test` 56/56 | 通过 |
| `08_测试/p0_cases.json` 回归用例 | 尚无（D-63 ❌，第 8 步未到）→ 按口径跳过并写明：回归风险带入第 7/8 步 | 转第 7 步 |
| 并发/幂等（BatchAggregator ack） | 见 P1-2：写失败后 `pendingAcks` 残留被下一批成功 flush 一并提交，丢消息；写失败无 3 次重试/DLT | **P1**（需 5A 修） |
| 事务边界 | 批量写逐条 `jdbc.update`（`IdempotentOrderWriter.java:52-56`）无显式事务；ODKU 幂等语义本身不依赖事务，可接受；但失败批的补偿缺失见 P1-2 | P2（与 P1-2 合并修） |
| 异步任务/定时 | `BatchAggregator` 定时 `scheduleWithFixedDelay` + `@PreDestroy` 未 flush 余量（D-41 要求「关闭时 flush 余量」，`BatchAggregator.java:59-64` 只 `shutdownNow()` 未 flush） | P2（D-41 为 ⚠️，记为未实现分支） |
| 公共签名变更 | 全模块为新建，无老调用方；`common/*` 6 类仅被本仓引用 | 通过 |
| 影子同步正向一致 | smoke 仅证明 `equal=false` 路径；`checksumEqual=true` 分支与 D-14 写后同步仍待第 7 步（D-14 ⚠️、D-15 证据列已写明） | 转第 7 步（风险带入） |
| 限流/注入/超时链 | D-12/D-13/D-25/D-29/D-30 均维持 ⚠️；代码静态核对路径存在（`TokenBucketService.java:21-46` Lua 原子、`RateLimitInterceptor.java:31-53` 429+审计、`SqlExecuteAppService.java:161-218` 注入与主库兜底、`:300-305` 超时/maxRows） | 转第 6/8 步（未虚标） |

## 测试有效性（G6）

| 用例编号 | 断言打的字段/状态 | 是否仅断 mock 返回值/状态码 | 结论 |
|---|---|---|---|
| DialectAdapterTest（22） | `translated == 期望 SQL` 精确字符串 + `appliedRules` + `unsupported/reasons`，打的是真实 `DialectAdapter.translate` 输出 | 否（无 mock） | 有效；但未覆盖多段 `||`、`ROWNUM <= ?`、三参 TO_DATE（对应 P1/P2 缺口） |
| SqlGuardServiceTest（8） | 断言 `ErrorCode`（`SQL_403_DDL` 等）+ `SqlInfo.sqlType/hasStar/hasWhere/tables`，打真实 `guard()/analyze()` 抛错 | 否 | 有效；未覆盖注释前缀 DDL（D-22 漏洞未被测出） |
| RbacServiceTest（9） | 断言角色×SQL 类型矩阵与接口等级矩阵布尔值 | 否 | 有效 |
| SqlRouteServiceTest（5） | 断言 `hitShards` 具体列表（ds_a.t_order_1 / 4 片 / t_order_item_2） | 否 | 有效 |
| TokenBucketServiceTest（3） | 只测 `TokenBucketService.Bucket`（纯内存同口径副本），**未测** `LUA` 脚本/`tryAcquire` Redis 路径 | 否，但被测对象是并行实现而非生产路径 | 不算假绿（D-25 已标 ⚠️「Lua 待运行验证」）；风险：两套实现会漂移，须在第 6 步用真实 Redis 验 429/恢复 |
| PipelineTest（5） | `writeAll(events, lambda inserter)` 只断言 inserted/duplicateSkipped 计数；`OrderEvent.valid()` 与指标快照断言真实类 | 计数用例的 inserter 是替身（未打 ODKU/uk_event_id SQL） | 不算假绿（D-42 已标 ⚠️）；真幂等（`uk_event_id` 冲突 0 影响行）须第 6/7 步实跑 |
| ShadowVerifierTest（2） | 仅断言静态 `isEqual` 纯逻辑；`verify()` 的 SQL/逐片比对未覆盖 | 否 | 不算假绿（D-15 的 ✅ 依据是 smoke 实跑，已注明 eq=true 正向未验） |
| SqlDigestTest（2） | 断言脱敏结果串与 512 截断长度 | 否 | 有效 |
| smoke.py（26 条，留档） | 断言业务字段：`data.status=UP`、`hitShards=['ds_a.t_order_1']`、`rows=[[1000]]`、`rowCount==1`、`code==SQL_403_DDL` 等；非仅断 200 | 否（真实 HTTP+真实 DB，但本轮禁起栈未复跑） | 有效；`execute_resp_5_fields`/`datasources_4_mysql_ok` 两条偏弱（只查键存在/≥4） |

**G6 结论**：未发现「把断言打在 mock 返回值/仅断 200」的假绿 ✅ 用例；两处被测对象与生产路径不完全一致（TokenBucket 的 Bucket 副本、PipelineTest 的 lambda inserter）已分别由 D-25/D-42 的 ⚠️ 状态兜住，不属于虚标。

## 风险变更确认（G5 · 只留痕不停人）

| 关键项 | 留痕（一句话） | approved_commit |
|---|---|---|
| 鉴权与权限 | T-09：`TokenService` HMAC-SHA256 + `AuthInterceptor` + `RbacService` 矩阵已实现并经 smoke 401/403 实证；但 DDL 伪装绕过闸门（P1-1）属本项缺陷，须返工后重审 | N/A（无独立 git 仓库；工作流仓库 HEAD 7f41801，本项目 untracked，基线=派卡快照） |
| 错误码契约 | T-08：`ErrorCode` 18 码 + `GlobalExceptionHandler` 统一映射，与架构 §5.2 一致，smoke 命中 6+ 码 | 同上 |
| Schema | T-01：`scripts/init_db.py` 内嵌 DDL（16 张物理分片表 + 3 审计表 + 8 影子表），`IF NOT EXISTS` 幂等；与映射「实现落点」列的 `db/init/*.sql` 不一致（已注记） | 同上 |
| 并发·幂等 | T-11 令牌桶 Lua 原子（未实跑，⚠️）；T-18 `uk_event_id` + ODKU（单测仅计数，未实跑，⚠️）；`BatchAggregator` 失败批 ack 残留（P1-2）须修 | 同上 |
| 端口与启动脚本 | T-01/T-27：`devctl.py`/`kafka-start.py`/`compose` 端口 8099/3311–3314/6382/9092/9093 与架构一致；`produce_events.py` 与 `kafka-start.py` 的 Kafka 目录口径不一致（P2-6） | 同上 |
| 密钥与环境变量 | `application.yml` 全部 `${DBAM_*}` 占位；SAST rc=0；`.env` 仅在本机 `05_代码/.env`，不入代码 | 同上 |
| 代码冻结点 | jar 109,217,944 B @ 2026-12-26 06:12:03 与源码一致；冻结声明 `05_代码/docs/后端开发实现文档.md` §7.5；本评审只改映射表两列 + 本报告，未动代码 | 同上 |

## 误报与已确认不修 / 不作为缺陷

- `env_preflight --verify-config` rc=1：工具按模板同目录找 `.env`，本项目用 `05_代码/.env`（`devctl.py`/`compose --env-file` 已按此口径），已记 `_问题台账.md` P2，**不算产品缺陷**。
- `shadow_verify` `checksumEqual=false`：`shadow_db` 初始为空、只经写路径同步（smoke 的 1 条写入），静态快照口径下属预期；已注明其「相等」正向分支留第 7 步，**不虚标、不阻塞**。
- `05_代码/frontend/` 只有 `_本目录说明.md`：internal-tool 无前端属既定范围（5B 不适用），非缺失。
- `MetaService.shards()` 与 `SlowSqlRecorder.query` 的字符串拼接已带白名单/内部下标并附 SAST 复核注释，SAST 亲跑 rc=0，**不算注入面**。

## 返工清单（回 5A，按优先级）

1. **P1-1**（必修）：`SqlGuardService` 识别 DDL 前先剥离注释/多空白（或用 JSqlParser 语句类型：非 Select/Insert/Update/Delete 一律 `DDL`/`OTHER` 并拒绝；`RbacService.allowed(admin,"OTHER"/"DDL")` 不应在闸门后放行）；补注释前缀 DDL 单测（`/* c */ DROP ...`、`-- c\nDROP ...`、`# c\nCREATE ...`）。
2. **P1-2**（必修）：`BatchAggregator` 写失败时保留该批（或把失败批转 DLT + 写 t_dlq），只 ack 已成功写出的批次；补「写失败后成功 flush 不误 ack 旧批次」单测。
3. **P2-1**：统一 `dbam.sql.*` 与 `dbam.token.*` 配置键（二选一），避免 yml 配置失效。
4. **P2-2**：`DialectAdapter` 修多段 `||` 串联（循环包裹到单表达式）、`ROWNUM <= ?` 与三参/非 `yyyy-mm-dd` TO_DATE 按「拿不准就拒绝」处理；D-35/D-32/D-34 已降 ⚠️，修完重验再回填 ✅。
5. **P2-3/P2-4/P2-5/P2-6**：清理 `pom.xml.bak_0512` 与嵌套日志目录；补文档 §2/§4 落点更正；输入校验缺口按第 6 步口径统一；`produce_events.py` 与 `kafka-start.py` 共用 Kafka 目录解析；补 `@PreDestroy` flush 余量。

> 复跑环境：Windows PowerShell 5 / JDK17.0.19 / Maven 3.9.16 离线仓库；本轮未启动任何服务/容器（遵守卡片禁止项），运行期验证归第 6 步。

## 收尾自证（原始输出）

```
> git -C D:\lg\project\工作流测试 rev-parse HEAD
7f418013185bd03bca1d9c7036c7edadf080e2ad

> git -C D:\lg\project\工作流测试 status --porcelain -- projects/db-access-middleware-sharding
?? projects/db-access-middleware-sharding/
```