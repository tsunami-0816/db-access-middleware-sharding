package com.dbam.app;

import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import com.dbam.common.PoolWaitContext;
import com.dbam.common.SqlDigest;
import com.dbam.common.TraceContext;
import com.dbam.service.AuditService;
import com.dbam.service.DialectAdapter;
import com.dbam.service.InjectConfigService;
import com.dbam.service.RbacService;
import com.dbam.service.RouteStatsCollector;
import com.dbam.service.ShadowSyncService;
import com.dbam.service.SlowSqlRecorder;
import com.dbam.service.SqlGuardService;
import com.dbam.service.SqlRouteService;
import com.dbam.service.TokenService;
import org.apache.shardingsphere.infra.hint.HintManager;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import javax.sql.DataSource;
import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.sql.SQLException;
import java.sql.SQLTimeoutException;
import java.sql.Timestamp;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * L3 SQL 入口引擎应用服务（D-18~D-22 / D-25~D-31 / D-12 / D-14）：
 * 顺序：方言适配（可选）→ JSqlParser 解析 → 白名单 5 闸 → RBAC → maxRows/timeout 归一 →
 * 注入模拟（读路径：delay_ms/read_timeout_ms）→ 执行（超时读走主库兜底，HintManager.setWriteRouteOnly）
 * → 影子同步（写路径）→ 审计落 t_sql_audit → 慢 SQL 落 t_slow_sql → 返回 data。
 */
@Service
public class SqlExecuteAppService {
    private static final Logger log = LoggerFactory.getLogger(SqlExecuteAppService.class);
    private static final Pattern HINT_MASTER = Pattern.compile("(?is)^\\s*/\\*\\s*HINT\\s*:\\s*master\\s*\\*/");
    private static final DateTimeFormatter TS_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss");

    private final DataSource dataSource;
    private final SqlGuardService guard;
    private final RbacService rbac;
    private final DialectAdapter dialect;
    private final SqlRouteService route;
    private final InjectConfigService inject;
    private final AuditService audit;
    private final SlowSqlRecorder slowSql;
    private final ShadowSyncService shadowSync;
    private final RouteStatsCollector routeStats;

    private final int maxSqlLength;
    private final int maxParams;
    private final int maxRowsDefault;
    private final int maxRowsHard;
    private final int timeoutDefaultMs;
    private final int timeoutMaxMs;

    public SqlExecuteAppService(DataSource dataSource, SqlGuardService guard, RbacService rbac, DialectAdapter dialect,
                                SqlRouteService route, InjectConfigService inject, AuditService audit,
                                SlowSqlRecorder slowSql, ShadowSyncService shadowSync, RouteStatsCollector routeStats,
                                // 5.5 评审 P2-1：键名统一用 application.yml 的 dbam.sql.*（原 dbam.token.* 在 yml 里不存在 → 配置失效，靠默认值同值掩盖）
                                @Value("${dbam.sql.max-sql-length:4000}") int maxSqlLength,
                                @Value("${dbam.sql.max-params:100}") int maxParams,
                                @Value("${dbam.sql.default-max-rows:100}") int maxRowsDefault,
                                @Value("${dbam.sql.max-rows:500}") int maxRowsHard,
                                @Value("${dbam.sql.default-timeout-ms:3000}") int timeoutDefaultMs,
                                @Value("${dbam.sql.max-timeout-ms:5000}") int timeoutMaxMs) {
        this.dataSource = dataSource;
        this.guard = guard;
        this.rbac = rbac;
        this.dialect = dialect;
        this.route = route;
        this.inject = inject;
        this.audit = audit;
        this.slowSql = slowSql;
        this.shadowSync = shadowSync;
        this.routeStats = routeStats;
        this.maxSqlLength = maxSqlLength;
        this.maxParams = maxParams;
        this.maxRowsDefault = maxRowsDefault;
        this.maxRowsHard = maxRowsHard;
        this.timeoutDefaultMs = timeoutDefaultMs;
        this.timeoutMaxMs = timeoutMaxMs;
    }

    public static class ExecResult {
        public List<String> columns = new ArrayList<>();
        public List<List<Object>> rows = new ArrayList<>();
        public int rowCount;
        public boolean limited;
    }

    public Map<String, Object> execute(TokenService.TokenInfo token, SqlExecuteRequest req) {
        long t0 = System.nanoTime();
        String traceId = TraceContext.getOrNew();
        AuditService.AuditRecord rec = new AuditService.AuditRecord();
        rec.traceId = traceId;
        rec.operator = token.operator();
        rec.role = token.role();

        String sql = req == null ? null : req.sql;
        List<Object> params = new ArrayList<>();
        if (req != null && req.params != null) {
            params.addAll(req.params);
        }
        String sqlType = "OTHER";
        String digest = "";
        try {
            if (sql == null || sql.isBlank()) {
                throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "sql 不能为空");
            }
            if (sql.length() > maxSqlLength) {
                throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "sql 长度超过上限 " + maxSqlLength);
            }
            if (params.size() > maxParams) {
                throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "params 数量超过上限 " + maxParams);
            }
            // 方言适配（可选）：dialect=oracle 先改写再走 L3；无法安全转换 → 拒绝，不做硬转
            if (req != null && req.dialect != null && "oracle".equalsIgnoreCase(req.dialect)) {
                DialectAdapter.Result tr = dialect.translate(sql);
                if (tr.unsupported) {
                    rec.sqlType = "OTHER";
                    rec.sqlDigest = SqlDigest.digest(sql);
                    throw new BizException(ErrorCode.SQL_400_DIALECT_UNSUPPORTED,
                            "方言无法安全转换，需人工改写: " + String.join(",", tr.reasons));
                }
                sql = tr.translated;
            }
            digest = SqlDigest.digest(sql);
            rec.sqlDigest = digest;
            // L3 步 4：解析（多语句 / 解析失败 → 400）
            SqlGuardService.SqlInfo info = guard.analyze(sql);
            sqlType = info.sqlType;
            rec.sqlType = sqlType;
            // L3 步 5：白名单 5 闸
            guard.check(info);
            // L3 步 6：RBAC
            if (!rbac.allowed(token.role(), sqlType)) {
                throw new BizException(ErrorCode.AUTH_403_ROLE_DENIED, "角色 " + token.role() + " 不允许执行 " + sqlType);
            }
            // L3 步 7：执行参数归一 + 注入 + 执行
            int maxRows = resolveMaxRows(req == null ? null : req.maxRows);
            int timeoutMs = resolveTimeout(req == null ? null : req.timeoutMs);
            List<String> hitShards = route.hitShards(sqlType, sql, params, info.tables);
            final boolean write = !"SELECT".equals(sqlType);
            final boolean hintMaster = "SELECT".equals(sqlType) && HINT_MASTER.matcher(sql).find();

            long injectDelay = 0L;
            long injectTimeout = 0L;
            if (!write && !hintMaster) {
                injectDelay = inject.getReadDelayMs();
                injectTimeout = inject.getReadTimeoutMs();
            }
            long simulated = Math.max(injectDelay, injectTimeout);
            boolean injectedTimeout = !write && !hintMaster && simulated > timeoutMs;

            ExecResult er;
            boolean degraded = false;
            String degradedReason = null;
            PoolWaitContext.begin();
            long poolWaitMs;
            try {
                if (injectedTimeout) {
                    // 注入读超时模拟：不真等，直接判定从库读超时 → 切主库重试 1 次
                    log.info("[INJECT] 模拟从库读超时 readDelayMs={} readTimeoutMs={} clientTimeoutMs={} → 切主库重试",
                            injectDelay, injectTimeout, timeoutMs);
                    try {
                        er = runOnce(sql, params, timeoutMs, maxRows, true);
                    } catch (SQLException ex2) {
                        throw new BizException(ErrorCode.SQL_400_TIMEOUT, "读超时且主库兜底失败: " + ex2.getMessage());
                    }
                    degraded = true;
                    degradedReason = "READ_TIMEOUT_FALLBACK_MASTER";
                    routeStats.record(new RouteStatsCollector.SqlInfoHolder("READ_FALLBACK_MASTER"));
                } else {
                    if (simulated > 0) {
                        sleep(simulated);
                    }
                    try {
                        er = runOnce(sql, params, timeoutMs, maxRows, hintMaster);
                        if (write) {
                            routeStats.record(new RouteStatsCollector.SqlInfoHolder("WRITE_MASTER"));
                        } else if (hintMaster) {
                            routeStats.record(new RouteStatsCollector.SqlInfoHolder("READ_MASTER_HINT"));
                        } else {
                            routeStats.record(new RouteStatsCollector.SqlInfoHolder("READ_SLAVE"));
                        }
                    } catch (SQLException ex) {
                        if (!write && !hintMaster && isTimeout(ex)) {
                            log.info("[FALLBACK] 读超时（{}）→ 切主库重试 1 次", ex.toString());
                            try {
                                er = runOnce(sql, params, timeoutMs, maxRows, true);
                            } catch (SQLException ex2) {
                                throw new BizException(ErrorCode.SQL_400_TIMEOUT, "读超时且主库兜底失败: " + ex2.getMessage());
                            }
                            degraded = true;
                            degradedReason = "READ_TIMEOUT_FALLBACK_MASTER";
                            routeStats.record(new RouteStatsCollector.SqlInfoHolder("READ_FALLBACK_MASTER"));
                        } else if (isTimeout(ex)) {
                            throw new BizException(ErrorCode.SQL_400_TIMEOUT, "SQL 执行超时（" + timeoutMs + "ms）");
                        } else {
                            throw ex;
                        }
                    }
                }
                poolWaitMs = PoolWaitContext.current().poolWaitMs;
            } finally {
                PoolWaitContext.end();
            }

            long elapsedMs = (System.nanoTime() - t0) / 1_000_000L;
            String hitStr = String.join(",", hitShards);
            // 写路径：影子库同步（失败不影响主写，只记 SHADOW_FAIL 审计）
            if (write) {
                shadowSync.afterWrite(sqlType, sql, params);
            }
            rec.hitShards = hitStr;
            rec.elapsedMs = (int) Math.min(Integer.MAX_VALUE, elapsedMs);
            rec.rowCount = er.rowCount;
            rec.limited = er.limited;
            rec.rateLimited = false;
            rec.degraded = degraded;
            rec.status = "OK";
            rec.errorCode = null;
            audit.record(rec);
            slowSql.maybeRecord(traceId, token.operator(), digest, sqlType, hitStr, elapsedMs, Math.max(0L, poolWaitMs), er.rowCount);

            Map<String, Object> data = new LinkedHashMap<>();
            data.put("traceId", traceId);
            data.put("columns", er.columns);
            data.put("rows", er.rows);
            data.put("rowCount", er.rowCount);
            data.put("elapsedMs", elapsedMs);
            data.put("hitShards", hitShards);
            data.put("limited", er.limited);
            data.put("rateLimited", false);
            data.put("degraded", degraded);
            if (degradedReason != null) {
                data.put("degradedReason", degradedReason);
            }
            log.info("[EXEC] trace={} op={} type={} elapsedMs={} rows={} hit={} degraded={}",
                    traceId, token.operator(), sqlType, elapsedMs, er.rowCount, hitStr, degraded);
            return data;
        } catch (BizException be) {
            rec.sqlType = sqlType;
            rec.sqlDigest = digest;
            rec.elapsedMs = (int) ((System.nanoTime() - t0) / 1_000_000L);
            ErrorCode ec = be.getErrorCode();
            if (ec == ErrorCode.SQL_400_TIMEOUT) {
                rec.status = "TIMEOUT";
            } else if (ec == ErrorCode.SQL_500_EXEC) {
                rec.status = "ERROR";
            } else {
                rec.status = "DENIED";
            }
            rec.errorCode = ec.code();
            audit.record(rec);
            throw be;
        } catch (SQLException se) {
            rec.sqlType = sqlType;
            rec.sqlDigest = digest;
            rec.elapsedMs = (int) ((System.nanoTime() - t0) / 1_000_000L);
            rec.status = "ERROR";
            rec.errorCode = ErrorCode.SQL_500_EXEC.code();
            audit.record(rec);
            log.warn("[EXEC] 执行异常 trace={} : {}", traceId, se.toString());
            throw new BizException(ErrorCode.SQL_500_EXEC, "数据库执行异常: " + se.getMessage());
        } catch (RuntimeException re) {
            rec.sqlType = sqlType;
            rec.sqlDigest = digest;
            rec.elapsedMs = (int) ((System.nanoTime() - t0) / 1_000_000L);
            rec.status = "ERROR";
            rec.errorCode = ErrorCode.SYS_500.code();
            audit.record(rec);
            throw re;
        }
    }

    /** 单次执行：Statement.setQueryTimeout + setMaxRows(maxRows+1 判 limited) + 手动读结果集。 */
    private ExecResult runOnce(String sql, List<Object> params, int timeoutMs, int maxRows, boolean writeRouteOnly) throws SQLException {
        HintManager hint = null;
        if (writeRouteOnly) {
            hint = HintManager.getInstance();
            hint.setWriteRouteOnly();
        }
        try (Connection conn = dataSource.getConnection()) {
            int seconds = Math.max(1, (int) Math.ceil(timeoutMs / 1000.0));
            try (PreparedStatement ps = conn.prepareStatement(sql)) {
                ps.setQueryTimeout(seconds);
                if (maxRows > 0) {
                    ps.setMaxRows(maxRows + 1);
                }
                for (int i = 0; i < params.size(); i++) {
                    bind(ps, i + 1, params.get(i));
                }
                boolean hasRs = ps.execute();
                ExecResult er = new ExecResult();
                if (hasRs) {
                    try (ResultSet rs = ps.getResultSet()) {
                        ResultSetMetaData md = rs.getMetaData();
                        int cols = md.getColumnCount();
                        List<String> columns = new ArrayList<>(cols);
                        for (int i = 1; i <= cols; i++) {
                            columns.add(md.getColumnLabel(i));
                        }
                        List<List<Object>> rows = new ArrayList<>();
                        while (rs.next()) {
                            if (rows.size() >= maxRows) {
                                er.limited = true;
                                break;
                            }
                            List<Object> row = new ArrayList<>(cols);
                            for (int i = 1; i <= cols; i++) {
                                row.add(normalize(rs.getObject(i)));
                            }
                            rows.add(row);
                        }
                        er.columns = columns;
                        er.rows = rows;
                        er.rowCount = rows.size();
                    }
                } else {
                    int uc = ps.getUpdateCount();
                    er.rowCount = Math.max(0, uc);
                }
                return er;
            }
        } finally {
            if (hint != null) {
                hint.close();
            }
        }
    }

    private static void bind(PreparedStatement ps, int idx, Object v) throws SQLException {
        if (v == null) {
            ps.setObject(idx, null);
            return;
        }
        if (v instanceof Integer || v instanceof Long || v instanceof Short) {
            ps.setLong(idx, ((Number) v).longValue());
        } else if (v instanceof Double || v instanceof Float || v instanceof BigDecimal) {
            ps.setBigDecimal(idx, new BigDecimal(v.toString()));
        } else if (v instanceof Boolean b) {
            ps.setBoolean(idx, b);
        } else {
            ps.setObject(idx, v);
        }
    }

    private static Object normalize(Object v) {
        if (v == null) {
            return null;
        }
        if (v instanceof Timestamp ts) {
            return ts.toLocalDateTime().format(TS_FMT);
        }
        if (v instanceof java.sql.Date d) {
            return d.toLocalDate().toString();
        }
        if (v instanceof java.sql.Time t) {
            return t.toLocalTime().toString();
        }
        if (v instanceof byte[] b) {
            return Base64.getEncoder().encodeToString(b);
        }
        return v;
    }

    private int resolveMaxRows(Integer v) {
        if (v == null) {
            return maxRowsDefault;
        }
        if (v < 1) {
            throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "maxRows 必须 ≥ 1");
        }
        if (v > maxRowsHard) {
            throw new BizException(ErrorCode.SQL_403_ROW_LIMIT, "maxRows 超过上限 " + maxRowsHard);
        }
        return v;
    }

    private int resolveTimeout(Integer v) {
        if (v == null || v < 1) {
            return timeoutDefaultMs;
        }
        return Math.min(v, timeoutMaxMs);
    }

    private static boolean isTimeout(Throwable t) {
        Throwable c = t;
        int depth = 0;
        while (c != null && depth++ < 12) {
            if (c instanceof SQLTimeoutException) {
                return true;
            }
            String m = c.getMessage();
            if (m != null) {
                String low = m.toLowerCase(Locale.ROOT);
                if (low.contains("timeout") || low.contains("timed out") || low.contains("time out")
                        || low.contains("statement cancelled") || low.contains("interrupted")) {
                    return true;
                }
            }
            c = c.getCause();
        }
        return false;
    }

    private static void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
        }
    }
}