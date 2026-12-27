# 第 5.5 步 独立代码 Review 报告（R2 重审）
- reviewer 上下文：新对话评审员（未参与 5A/5B 编写）
结论：🟢 通过

- 审查范围：`05_代码/backend`（主代码 52 类 + 9 测试类，**重点全读** 5A 返修改动的 4 个主类 `SqlGuardService` / `BatchAggregator` / `DialectAdapter` / `SqlExecuteAppService` 与 `application.yml`、`logback-spring.xml`）、`scripts/{produce_events.py,kafka-start.py,devctl.py,init_db.py}`、`05_代码/docs/后端开发实现文档.md`（§2/§4/§7.5/§7.6）、`_设计实施映射表.md`（66 行，逐行核对 5.5 R1 降级的 4 行 + 5A 回填的 4 行 + 抽查 P0 ✅ 行）、`06_冒烟/evidence/`（仅作对照，不作结论依据）、`05.5_代码Review/代码Review报告_R1.md`（只作对照，不作 R2 结论依据）。5B 前端不适用（internal-tool 纯后端）。
- approved_commit：N/A（无独立 git 仓库；工作流仓库 HEAD 7f41801，本项目目录 untracked，基线=派卡快照）
- 代码冻结点：`05_代码/backend/target/dbam-app.jar` **109,225,860 字节 @ 2026-12-26 07:20:48**（`Get-Item` 实查与卡面一致）；源码最后一次改动为 `service/DialectAdapter.java` 07:19:22（`Get-ChildItem` 实查），jar 打包时间晚于全部源码改动，源码与 jar 对应；《代码冻结声明》位置 `05_代码/docs/后端开发实现文档.md` §7.5（L157-161）+ §7.6（L163-181）。R1 之后改动文件共 10 个（4 主类 + 1 yml + 3 测试类 + `scripts/produce_events.py` + 文档），无越界改动。
- 映射表复核：复核 R1 降级的 4 行（D-22 / D-32 / D-34 / D-35）→ 源码 + 主动探针 + 单测三方复核，**均名副其实，维持/回到 `✅已实现已验证`，未发现需降级行**；R1 保持 ⚠️ 的 D-41/D-44 复核返修证据属实、仍维持 `⚠️已实现未验证`（Kafka 运行期属第 6/7 步）；顺带把 10 行「验证证据」列的过期测试计数/落点注记更正（D-21 8→12、D-33 22→31、D-36 22→31、D-38 22→31、D-62 56→72/9 测试类、D-49 落点注记、D-60/D-61/D-41/D-44 追加 R2 复核注记），**状态列零变更**。

## 复跑记录（本评审员亲跑，非引用 5A 自评）

| 命令 | 环境 | rc | 输出摘要 |
|---|---|---|---|
| `mvn -o -B test`（cwd=`05_代码\backend`） | `JAVA_HOME=D:\java\jdk-17`；`MAVEN_OPTS=-Xmx320m -XX:+UseSerialGC` | 0 | `Tests run: 72, Failures: 0, Errors: 0, Skipped: 0`；BUILD SUCCESS；明细：SqlDigest 2 / BatchAggregator 3 / Pipeline 5 / DialectAdapter 31 / Rbac 9 / ShadowVerifier 2 / SqlGuard 12 / SqlRoute 5 / TokenBucket 3（Total time 01:05 min） |
| `py -3.11 -X utf8 scripts\design_impl_check.py projects/db-access-middleware-sharding --stage 4`（cwd=工作流目录） | — | 0 | 66 条全部「⏳ 归后续阶段」→ 结构未被改坏；「✅ 通过：本阶段无阻塞项」 |
| `py -3.11 -X utf8 scripts\security_scan_secrets.py projects/db-access-middleware-sharding --sast` | — | 0 | 「✅ 生产代码未发现硬编码密钥或敏感信息」+「SAST 62 个源文件 / 6 条规则未发现已知代码级风险模式」 |
| Java 独立探针（`java -cp target/classes;<webapp 依赖 cp> %TEMP%\dbam_probe_r2\Probe.java`，探针源码在系统 TEMP，不落项目） | JDK17（`java.exe -Dfile.encoding=UTF-8`） | 0 | `=== SUMMARY pass=15 fail=0 ===`；关键输出见下节「R2 逐条复核」 |
| `git -C D:\lg\project\工作流测试 rev-parse HEAD` / `status --porcelain -- projects/db-access-middleware-sharding` | — | 0 | `7f418013185bd03bca1d9c7036c7edadf080e2ad` / `?? projects/db-access-middleware-sharding/`（原文见文末） |

## R2 逐条复核 R1 必改项（含探针原文）

| R1 项 | 复核方式（文件:行号 / 命令输出原文） | R2 判定 |
|---|---|---|
| **P1-1** 注释前缀 DDL 绕过（`SqlGuardService`） | `service/SqlGuardService.java:38`（`DML_TYPES` 仅 SELECT/INSERT/UPDATE/DELETE）、`:41-68`（`stripLeadingComments` 剥块注释/`--`/`#`/空白/BOM）、`:111-116`（解析失败先剥注释再判 DDL 关键字）、`:130-134`（解析成功但非四类 → 一律 `DDL`）、`:150-152`（`check()` 先判 DDL/非 DML → `SQL_403_DDL`）；`app/SqlExecuteAppService.java:146-154` 顺序 `analyze → check → rbac`，DDL 在 RBAC 前被拒，**admin 也无法经 execute 下推**。探针原文：`/* c */ DROP TABLE t_order -> REJECT code=SQL_403_DDL`；`-- c\nDROP TABLE t_order -> REJECT code=SQL_403_DDL`；`# c\nCREATE TABLE t_x (id BIGINT) -> REJECT code=SQL_403_DDL`；`/* c */ /* d */ TRUNCATE TABLE t_order -> REJECT code=SQL_403_DDL`；`\r\n  -- c\r\nALTER TABLE ... -> REJECT code=SQL_403_DDL`；对照回归：`/* c */ SELECT id FROM t_order WHERE user_id = 1 LIMIT 5 -> PASS type=SELECT tables=[t_order]`、`/* c */ DELETE FROM t_order -> REJECT SQL_403_DELETE_NO_WHERE`、多语句 → `SQL_400_MULTI_STATEMENT`；`SqlGuardServiceTest 12/12` 通过。附加探测（MySQL 版本注释 `/*!50000 DROP TABLE t_order */` → `SQL_400_PARSE_ERROR`；`SELECT ... /*!50000 ; DROP TABLE t_order */` → `SQL_400_MULTI_STATEMENT`）：**均被拒，不构成绕过**（只是错误码为解析/多语句而非 DDL，记录为观察项） | **已修正确，无回归** |
| **P1-2** 写失败后误 ack 旧批 / 无 DLT（`BatchAggregator`） | `pipeline/BatchAggregator.java:39-49`（`Chunk{events, ack, failures, lastAttemptAt}`，ack 与批绑定）、`:115-133`（`add`：空批立即 ack；满阈值触发 flush）、`:142-156`（定时检查：失败批在退避窗口内不重试）、`:163-195`（`flushNow`：仅 `writer.writeAll` 成功后 `buffer.removeAll(batch)` 再逐 Chunk ack；失败走 `onWriteFailure` 并 `return 0`）、`:198-217`（失败整批留缓冲、`failures++`、不 ack；`failures > maxRetries` 的 Chunk 逐个 `deadLetter` 后移出缓冲并 ack）、`:220-253`（逐条 `kafkaTemplate.send(dltTopic, eventId, payload=事件JSON)` + `INSERT INTO t_dlq(topic, partition_no, offset_no, event_id, payload, error_msg, retry_count, status='PENDING')`；列与 `scripts/init_db.py:115-128` 表结构一致）、`:94-113`（`@PreDestroy` 先 flush 余量再 shutdownNow）；`OrderEventConsumer.java:48-60`（坏事件先 DLT+t_dlq，good 交 `aggregator.add(good, ack)`，good 空则 `add` 内立即 ack）。探针原文（Mockito 替身 KafkaTemplate / NamedParameterJdbcTemplate，`write-max-retries=2`）：`[PASS] A.失败flush不ack旧批 -> flushed=0 ack1=0 pending=2`；`[PASS] A.重试成功只ack写成功批 -> flushed=3 ack1=1 ack2=1 pending=0 writerCalls=2 dltSent=0 t_dlq=0`；`[PASS] B.重试耗尽后DLT+t_dlq+ack -> afterFirstOk=true afterSecondOk=true ack=1 pending=0 dltSent=2 tDlq=2 dlqCount=2`（`t_dlq SQL: INSERT INTO t_dlq(topic, partition_no, offset_no, event_id, ...)`、`DLT send: order_events.DLT|x1|{"eventId":"x1",...}`）；`[PASS] C.@PreDestroy flush 余量并 ack -> ack=1 pending=0 writerCalls=1`；`[PASS] D.maxRetries=0 首败即转DLT -> ack=1 dltSent=1 tDlq=1`；`BatchAggregatorTest 3/3` 通过 | **已修正确，无回归**；写路径退避周期用 `flush-interval-ms`(1000ms) 而非 D-44 文本的 200/400/800ms（D-44 仍 ⚠️，留第 6 步口径确认，见观察项） |
| **P2-1** 配置键 `dbam.token.*` → `dbam.sql.*` | `SqlExecuteAppService.java:76-81` 6 个 `@Value`：`dbam.sql.{max-sql-length:4000, max-params:100, default-max-rows:100, max-rows:500, default-timeout-ms:3000, max-timeout-ms:5000}` 与 `application.yml:69-75` 六键**逐字一一对应**；`grep dbam.token.` 仅剩 `token.secret` / `token.default-ttl-sec`（`TokenService.java:28-29`、`AuthController.java:28`），与 `application.yml:66-68` 对上；`dbam.rate-limit.enabled`（`TokenBucketService.java:59` ↔ yml:77）、`dbam.pipeline.group`（`LagSampler.java:42` ↔ yml:89）、`dbam.pipeline.write-max-retries`（`BatchAggregator.java:72` ↔ yml:93）三个原先缺键已补齐；yml 值与 `@Value` 默认值同值，行为不变 | **已修正确** |
| **P2-2** `DialectAdapter` 三边界 | `service/DialectAdapter.java:169-230`（`rewriteRownum`：`ROWNUM <= ?`→`LIMIT ?`；`< ?`→`ROWNUM_BIND_LT`；`=`/`>` 等→`ROWNUM_UNSUPPORTED_FORM`；`depthAt>0` 子查询不改只 WARN；改写后 depth==0 残留→`ROWNUM_RESIDUAL`）、`:259-296`（`rewriteToDate`：仅两参且第二参字面量= `'yyyy-mm-dd'`（忽略大小写）→ `DATE '...'`；参数量≠2→`TO_DATE_ARGS`；格式串不符→`TO_DATE_FORMAT`；格式串非掩码字面量→`TO_DATE_FORMAT`）、`:361-387`（`rewritePipes`：U+2016 先归一为 ASCII `||`，循环逐段包裹支持嵌套括号/字面量掩码，扫描不出→`PIPE_UNSUPPORTED`，残留→`PIPE_RESIDUAL`）。探针原文：`SELECT id FROM t_order WHERE ROWNUM <= ? -> unsupported=false translated=SELECT id FROM t_order LIMIT ? rules=[ROWNUM_TO_LIMIT]`；`... user_id = ? AND ROWNUM <= ? -> ... WHERE user_id = ? LIMIT ?`；`ROWNUM < ? -> unsupported=true reasons=[ROWNUM_BIND_LT]`；`ROWNUM = 1 -> unsupported=true reasons=[ROWNUM_UNSUPPORTED_FORM]`；`SELECT * FROM (SELECT id FROM t_order WHERE ROWNUM <= 10) x WHERE ROWNUM <= 5 -> ... x LIMIT 5`（子查询内原样 + WARN）；`TO_DATE('2026-01-01','yyyy-mm-dd','x') -> unsupported=true reasons=[TO_DATE_ARGS]`；`TO_DATE('2026-01-01','yyyy/mm/dd') -> unsupported=true reasons=[TO_DATE_FORMAT]`；`TO_DATE('2026-01-01','yyyy-mm-dd') -> ... >= DATE '2026-01-01' rules=[DATE_PRECISION]`；`SELECT a || b || c FROM t_order -> SELECT CONCAT(CONCAT(a, b), c) FROM t_order`；`SELECT a ‖ b FROM t_order -> SELECT CONCAT(a, b) FROM t_order`；四段 `CONCAT(CONCAT(CONCAT(a, b), c), d)`；`'a‖b' AS s, a ‖ b -> 'a‖b' AS s, CONCAT(a, b)`；`DialectAdapterTest 31/31` 通过（原 22 条全绿无回归） | **已修正确，无回归**；`SELECT * FROM (SELECT ... WHERE ROWNUM <= 10) x`（**仅子查询内有 ROWNUM**）→ `unsupported=false` 且 ROWNUM 原样保留，属 D-32「只改最外层 + WARN」文字口径，记 P3 观察项 |
| **P2-3** 残留文件出交付树 | `Get-ChildItem 05_代码 -Recurse` 查 `*bak*` / `backend\05_代码` 均为空；`_archive\5A返修归档_20261226\` 内实存 `pom.xml.bak_0512`（4362 B）+ `nested_logs_05_代码\logs\app.log` | **已出交付树**；根因（`logback-spring.xml:4` 默认 `LOG_DIR=05_代码/logs` 相对路径 + `devctl.py:173` `cwd=BACKEND`）未改，第 6 步 `devctl up` 会再生成嵌套日志目录 → 记 P3 观察项，不阻断 |
| **P2-4** 文档落点更正 | `05_代码/docs/后端开发实现文档.md:37`（§2 #12 改为 `SlowSqlRecorder.query`）、`:58-60`（§4 Kafka 重试/DLT 新口径、t_slow_sql 落点、rwStats 累加方均更正并标 5.5 评审 P2-2/P2-4）、`:106`/`:159-161`（「工作流仓库是 git 仓库，本项目目录 untracked」措辞）、`:163-181`（新增 §7.6 返修记录表） | **已更正** |
| **P2-5** 输入校验口径 | 按 R1 建议留第 6 步未改（`SqlExecuteAppService.java:388-393` maxRows>500 仍抛 `SQL_403_ROW_LIMIT`、`<1` 仍 400；`TokenService.java:44` 无下限 60；`AuditService` from/to 无 400） | **符合预期**（第 6 步口径，D-12/D-25/D-27/D-30 未虚标，不阻断 R2） |
| **P2-6** 两脚本 Kafka 目录口径 | `scripts/produce_events.py:24-32` 与 `scripts/kafka-start.py:23-30` 逻辑逐字一致：`DBAM_KAFKA_DIR` 优先，否则 `_DEFAULT_TMP` 长度 ≤48 用 `PROJ/_tmp/kafka`，>48 落 `Path(PROJ.anchor)/"dbam-kafka"`；实测 `_DEFAULT_TMP=D:\lg\project\工作流测试\projects\db-access-middleware-sharding\_tmp\kafka`，`len=69 → resolved=D:\dbam-kafka`，且 `D:\dbam-kafka\kafka_2.13-3.8.0` 实存（`exists_short=True`） | **已统一** |

## 第一层 需求正确性

| 编号 | 核实方式（文件:行号 / 命令） | 结论 |
|---|---|---|
| D-22 白名单 5 闸（R1 降级 → 回 ✅） | 见上节 P1-1；`SqlGuardServiceTest 12/12`（含 4 条返修新增用例），探针 10 条输入全符合预期；`check()` 顺序 `DDL→表→DELETE→UPDATE→SELECT*`（`:148-174`） | ✅ 名副其实 |
| D-32 方言 ROWNUM（R1 降级 → 回 ✅） | 见上节 P2-2 探针 5 条；`DialectAdapterTest.java:199-229` 4 条新增用例通过 | ✅ 名副其实（边界口径同 D-32 文字） |
| D-34 方言 DATE 精度（R1 降级 → 回 ✅） | 见上节 P2-2 探针 3 条；`DialectAdapterTest.java:231-247` 2 条新增用例通过 | ✅ 名副其实 |
| D-35 方言 `‖`/`||`（R1 降级 → 回 ✅） | 见上节 P2-2 探针 5 条；`DialectAdapterTest.java:249-271` 3 条新增用例通过 | ✅ 名副其实 |
| D-41 管道批量聚合（⚠️ 维持） | 返修真实存在（`BatchAggregator.java` 重写），证据列所述 `BatchAggregatorTest 3/3` 亲跑通过；Kafka 监听运行期未验 → 仍 ⚠️ | ✅ 证据属实，状态维持 ⚠️ |
| D-44 重试/DLT（⚠️ 维持） | 写路径 DLT+t_dlq 已实现并探针实证（B 场景 dltSent=2/tDlq=2/dlqCount=2）；「Kafka 实跑待验证」属实 → 仍 ⚠️；退避周期与 D-44 文本 200/400/800ms 的差异记观察项（第 6 步定口径） | ✅ 证据属实，状态维持 ⚠️ |
| D-21 解析（✅） | `SqlGuardService.java:86-145`；`SqlGuardServiceTest 12/12` 亲跑（证据列 8/8 已更正为 12/12） | ✅ |
| D-33 NVL（✅） | `DialectAdapter.java:98-101`；`DialectAdapterTest 31/31` 亲跑（证据列 22/22 已更正为 31/31） | ✅ |
| D-36 SYSDATE（✅） | `DialectAdapter.java:136-139`；同上 31/31（证据列已更正） | ✅ |
| D-38 方言单测（✅） | `DialectAdapterTest 31/31` 亲跑（证据列 22/22 已更正为 31/31） | ✅ |
| D-62 自动化测试 ≥49（✅） | 亲跑 `mvn -o -B test`：**Tests run 72 / Failures 0 / Errors 0 / Skipped 0**，9 个测试类（证据列 56/8 类已更正为 72/9 类） | ✅ |
| D-49 慢 SQL 接口（✅） | `web/SlowSqlController.java:21-27` → `service/SlowSqlRecorder.java:60-91`；smoke `slow_sql_api 200 total=6`；映射「实现落点」列仍写 `AuditService`（笔误，非允许改列），已在「验证证据」列追加注记 | ✅（落点笔误已注记） |
| D-60 配置键（✅） | 见 P2-1 复核；`devctl.py` 启动 cwd=BACKEND → 读 application.yml 生效（`dbam.log-dir` 未设时走 logback 默认相对路径，见观察项） | ✅ |
| D-61 logback（✅） | `logback-spring.xml:4-24`（控制台+滚动文件+MDC traceId）；`05_代码/logs/app.log` 存在且含 `[traceId=...]`；证据列已追加 R2 注记（默认相对路径 + cwd=backend 会再生成嵌套日志目录） | ✅（路径口径注记） |
| 其余 P0 ✅ 行（D-01/02/03/04/05/08/09/10/11/15/17/18/19/20/23/24/26/27/28/31/37/39/46/48/59/65） | R1 已逐行核实；R2 确认 R1 之后这 26 行对应源码文件**未再改动**（`Get-ChildItem` 07:08 后改动清单仅 10 个文件，不含这些落点），且 `mvn -o -B test` 全绿、`design_impl_check --stage 4` 通过 → 未引入回归 | ✅ 维持 |

## 第二层 系统一致性

| 检查项 | 证据 | 结论 |
|---|---|---|
| 前后端字段/契约 | 无前端（internal-tool）；13 契约路径与控制器映射未改动（返修未改 Controller/ErrorCode/表结构/端口，见 §7.6 L180）；`/api/health/datasources` 补充路径仍在 | 通过 |
| 错误语义一致性 | `SqlGuardService.check()` 对非 DML 抛 `SQL_403_DDL`（`ErrorCode.java` 既有码，未新增）；`SqlExecuteAppService` 抛错顺序不变；`GlobalExceptionHandler` 未改；smoke 既有断言 `code==SQL_403_DDL` 仍成立 | 通过 |
| 权限矩阵落地 | `AuthInterceptor` + `@RequireRole` 未改；DDL 现在在 `check()` 阶段（RBAC 之前）即被拒 → admin 亦不能经 execute 下推 DDL（符合 04 §3） | 通过（P1-1 关闭） |
| 配置键一致性 | yml ↔ `@Value` 全量核对：`dbam.sql.*` 6 键一一对应（P2-1），`dbam.token.*` 仅 secret/default-ttl-sec，新增 `rate-limit.enabled` / `pipeline.group` / `pipeline.write-max-retries` 与代码读取键对齐 | 通过 |
| Kafka DLT / t_dlq 口径一致性 | `OrderEventConsumer.java:73-96` 与 `BatchAggregator.java:220-253` 的 t_dlq INSERT 列完全一致，且与 `init_db.py:115-128` 表结构、`DlqReplayService.java:45-56` 读取/更新字段（`event_id/payload/status/replayed_at`）对齐 | 通过 |
| 脚本 Kafka 目录口径 | `produce_events.py:24-32` ≡ `kafka-start.py:23-30`（P2-6） | 通过 |
| 文档 vs 代码落点 | `后端开发实现文档.md:37,58-60` 已与 `SlowSqlRecorder.query` / `SqlExecuteAppService` rwStats / `BatchAggregator` 新模型一致；§7.6 记录与实际改动文件一一对上 | 通过 |

## 第三层 回归

| 受影响模块 | 验证方式 | 结论 |
|---|---|---|
| 全量单测回归 | 亲跑 `mvn -o -B test`：72/72，Failures 0 / Errors 0 / Skipped 0（旧 56 条全绿 + 新 16 条：SqlGuard +4、Dialect +9、BatchAggregator +3） | 通过 |
| 改动面控制 | `Get-ChildItem` 查 07:08 后改动：仅 `SqlGuardService.java` / `BatchAggregator.java` / `SqlExecuteAppService.java` / `DialectAdapter.java` / `application.yml` / 3 个测试类 / `produce_events.py` / 文档（共 10 个），未动 Controller、ErrorCode、ShardingDataSourceConfig、pom、docker-compose、devctl、init_db | 通过（无越界改动） |
| 白名单闸门收紧的影响面 | 非 DML（含 `SET`/`GRANT`/`SHOW` 等旧 `OTHER` 类）从「admin 可放行」变为一律 `SQL_403_DDL`；13 契约接口仅接受 SELECT/INSERT/UPDATE/DELETE，无合法路径依赖 `OTHER` → 属设计口径收紧，非回归 | 通过（行为变化已说明） |
| 方言改写回归 | 原 22 条用例全绿；新增 9 条覆盖 R1 指出的 3 类边界；`NVL` / `SYSDATE` / 拒绝清单 / HINT 保留 / 空白折叠行为未变（`DialectAdapterTest` 31/31） | 通过 |
| 并发/幂等（BatchAggregator） | ack 与 Chunk 绑定，失败批不被后续成功批误 ack（探针 A + 单测）；`flushNow`/`add`/`pendingSize` 同锁互斥；重试耗尽转 DLT+t_dlq 后 ack（探针 B/D）；`@PreDestroy` flush 余量（探针 C）；`flushCheck` 退避窗口防 200ms 定时器风暴（`BatchAggregator.java:145-147,169-171`） | 通过（运行期 Kafka/DB 端到端留第 6 步，D-41/D-44 仍 ⚠️） |
| 异步/定时兜底 | `@PreDestroy` 先 `flush()` 再 `shutdownNow()`；`metrics.recordFailed(recordConsumed)` 口径与原先一致（`OrderEventConsumer.java:58` / `BatchAggregator.java:214`） | 通过 |
| `08_测试/p0_cases.json` 回归用例 | 尚不存在（D-63 ❌，第 8 步未到）→ 按口径跳过并写明：回归风险带入第 7/8 步 | 转第 7/8 步 |
| 公共组件签名 | `BatchAggregator` 构造器新增 `kafkaTemplate`/`auditJdbc`/`write-max-retries`，唯一调用方 `OrderEventConsumer` 经 Spring 注入声明 `@Qualifier("pipelineKafkaTemplate")`/`@Qualifier("auditJdbc")`（`OrderEventConsumer.java:35-44`），对应 Bean 实存（`KafkaConfig.java:61-62`、`ShardingDataSourceConfig.java:107-112`）；`SqlGuardService.analyze` 唯一调用方 `SqlExecuteAppService.java:146` 顺序 `analyze→check→rbac` 正确 | 通过 |

## 测试有效性（G6）

| 用例编号 | 断言打的字段/状态 | 是否仅断 mock 返回值/状态码 | 结论 |
|---|---|---|---|
| SqlGuardServiceTest（12） | 断言 `BizException.errorCode`（`SQL_403_DDL` / `SQL_403_DELETE_NO_WHERE` / `SQL_403_TABLE_NOT_ALLOWED` / `SQL_400_MULTI_STATEMENT`）+ `SqlInfo.sqlType/tables/hasWhere/hasStar/hasLimit`；跑真实 `guard()/analyze()`，无 mock | 否 | 有效；新增 4 条覆盖块注释/行注释/`#` 注释/非 DML/合法 DML 带注释前缀，正对应 P1-1 |
| DialectAdapterTest（31） | 断言 `translated == 期望 SQL` 精确串 + `appliedRules` + `unsupported/reasons`，跑真实 `translate()`，无 mock | 否 | 有效；新增 9 条覆盖 `ROWNUM <= ?`/`< ?`/`=1`/嵌套子查询、三参 TO_DATE/非 ymd 格式、三段 `||`、U+2016、字面量内 U+2016 |
| BatchAggregatorTest（3） | 断言 `ack.calls`、`pendingSize()`、`writer.calls`、`metrics.snapshot()["dlqCount"/"failedTotal"...]`，并 `verify(kt,times(2)).send(eq("order_events.DLT"), anyString(), anyString())`、`verify(jdbc,times(2)).update(contains("t_dlq"), any(SqlParameterSource.class))`；被测对象是真实 `BatchAggregator`，仅用 FlakyWriter（故障注入）+ Mockito 替身 Kafka/JDBC 边界 | 否（替身只替外部 IO，不替被测逻辑） | 有效；**弱点**：单测未断言 t_dlq 参数内容（payload/event_id/status='PENDING'）与 DLT 发送的 key/value，仅断调用次数与 topic → R2 探针已补验参数与 SQL 列，建议第 6 步实跑复验（不构成假绿） |
| 既有 8 类原用例（56→保留 53 条非新增） | 同 R1 G6 结论：Rbac 9 / SqlRoute 5 / SqlDigest 2 / Shadow 2 / TokenBucket 3（Bucket 副本）/ Pipeline 5（lambda inserter）/ Dialect 原 22 | 否；TokenBucket/Pipeline 两处被测对象与生产路径不完全一致已由 D-25/D-42 的 ⚠️ 兜住 | 无假绿 ✅ 用例 |

**G6 结论**：R2 未发现「把断言打在 mock 返回值/仅断 200」的假绿用例；新增 3 个测试类/16 条用例均打真实业务状态（错误码、改写后的 SQL 字符串、ack 计数、缓冲余量、DLT/t_dlq 调用），不属虚标。未产生需记 `_问题台账.md` 的假绿条目（本轮亦不允许改台账）。

## 风险变更确认（G5 · 只留痕不停人）

| 关键项 | 留痕（一句话） | approved_commit |
|---|---|---|
| 鉴权与权限 | 返修把 DDL 拦截前移到 `SqlGuardService.check()`（`SqlGuardService.java:150-152`），在 RBAC 之前生效，admin 亦不可经 execute 执行 DDL；鉴权链 `TokenService/AuthInterceptor/RbacService` 未改动 | N/A（无独立 git 仓库；工作流仓库 HEAD 7f41801，本项目目录 untracked，基线=派卡快照） |
| 错误码契约 | 未新增/未改错误码（复用 `SQL_403_DDL` 等 18 码）与 HTTP 映射；非 DML 语句从 `OTHER` 收紧为 `DDL` 拒（行为收紧，契约码不变） | 同上 |
| Schema | 未改表结构；`BatchAggregator` 写 `db_audit.t_dlq` 的列与 `scripts/init_db.py:115-128` 一致（R2 探针核对 INSERT SQL 原文） | 同上 |
| 并发·幂等 | `BatchAggregator` 改为 Chunk{events,ack} 模型，ack 仅跟写成功/DLT 后的批绑定，失败批留缓冲退避重试；探针 A/B/C/D 4 项 PASS + `BatchAggregatorTest 3/3`；D-41/D-44 运行期端到端仍 ⚠️ 第 6 步 | 同上 |
| 端口与启动脚本 | 端口/`devctl.py`/`docker-compose.yml`/`kafka-start.py` 未改；`produce_events.py:24-32` 与 `kafka-start.py:23-30` 的 Kafka 目录口径已统一（实测双双解析到 `D:\dbam-kafka`，路径长 69>48） | 同上 |
| 密钥与环境变量 | 未新增硬编码；`application.yml` 全部 `${DBAM_*}` 占位；R2 亲跑 `security_scan_secrets.py --sast` rc=0（62 源文件 / 6 规则未命中） | 同上 |
| 代码冻结点 | `target/dbam-app.jar` 109,225,860 B @ 2026-12-26 07:20:48（晚于全部源码末改 07:19:22）；R2 仅写本报告 + 映射表「状态/验证证据」列，未动代码 | 同上 |

## 误报与已确认不修 / 观察项（P3，不阻断）

- **R1 P2-5 输入校验缺口**（maxRows>500 抛 403、ttlSec 无下限、from/to 非法时间未 400）：按 R1 建议留第 6 步按实测口径统一，本轮未改，**不算 R2 缺陷**（对应行 D-12/D-25/D-27/D-30 均未虚标 ✅）。
- **子查询内 ROWNUM 残留**：`SELECT * FROM (SELECT id FROM t_order WHERE ROWNUM <= 10) x` → `unsupported=false` 且原样保留 ROWNUM（探针实测）；D-32 异常分支文字明确「子查询里多层 ROWNUM→只改最外层并记录 WARN」，实现与文字一致；但改写后终扫仅在 depth==0 检残留（`DialectAdapter.java:221-229`），此类输出在 MySQL 会报错。建议第 6 步决定是否升级为拒绝（不降级 D-32）。
- **D-44 退避周期口径**：写路径重试间隔复用 `flush-interval-ms`（默认 1000ms，`BatchAggregator.java:145,169`），与 D-44 文本「200/400/800ms」不同（消费端坏事件仍为 200/400/800ms，`OrderEventConsumer.java:63-69`）；D-44 仍 ⚠️，建议第 6 步统一口径或修订设计描述。
- **logback 日志目录根因**：`logback-spring.xml:4` 默认 `LOG_DIR=05_代码/logs`（相对路径），`devctl.py:173` 以 `cwd=BACKEND` 起 java → 运行期会在 `05_代码/backend/05_代码/logs/` 再生成一份日志（R1 P2-3 指出的残留已归档，根因未改）。建议第 6 步 `devctl.py` 传 `-Ddbam.log-dir=<绝对路径>` 或在启动前 mkdir/清理；不影响 R2 结论。
- **MySQL 版本注释**：`/*!50000 DROP TABLE t_order */` → `SQL_400_PARSE_ERROR`、行内 `/*!50000 ; DROP ... */` → `SQL_400_MULTI_STATEMENT`（探针实测），均被拒，非绕过；仅错误码非 `SQL_403_DDL`，不构成缺陷。
- **DLT 异步发送失败**：`BatchAggregator.deadLetter` 与 `OrderEventConsumer.handleBad` 均只捕获 `kafkaTemplate.send` 同步异常并记 ERROR，未挂回调观测异步失败；此时 `t_dlq` 仍写入 `PENDING` 可经 `/api/pipeline/dlq/replay` 重放兜底，与既有消费端口径一致，不单列为缺陷。
- **`05_代码/frontend/` 只有说明文件**：internal-tool 无前端属既定范围，非缺失（同 R1）。
- **映射表实现落点列笔误**：D-49 落点列写 `AuditService.java（t_slow_sql 查询）`，实际 `SlowSqlRecorder.java:60-91`（本轮只允许改「状态/验证证据」两列，已在 D-49 验证证据列追加注记）。

## 遗留第 6/7/8 步清单（不阻塞 R2）

1. D-41/D-44：Kafka 端到端实跑（`--bad` 坏事件、写失败注入 → DLT/t_dlq → `/api/pipeline/dlq/replay` 重放），并按实跑结果统一退避周期口径。
2. D-22 / D-32 / D-34 / D-35：经 `/api/sql/execute`、`/api/dialect/translate` 实跑复核（映射证据列已写明）。
3. P2-5 输入校验口径（Q-007）按第 6 步统一；`devctl.py` 启动补 `dbam.log-dir` 绝对路径避免嵌套日志目录。
4. D-53 / D-55 / D-63 仍 ❌（第 7/8 步）；`08_测试/p0_cases.json` 待第 8 步产出后回归。

## 收尾自证（原始输出）

```
> git -C D:\lg\project\工作流测试 rev-parse HEAD
7f418013185bd03bca1d9c7036c7edadf080e2ad

> git -C D:\lg\project\工作流测试 status --porcelain -- projects/db-access-middleware-sharding
?? projects/db-access-middleware-sharding/
```

> 复跑环境：Windows PowerShell 5 / JDK 17 / Maven 3.9 离线仓库；本轮未启动任何服务/容器/应用进程（遵守卡片禁止项），未做 git commit/push；运行期链路验证归第 6 步。