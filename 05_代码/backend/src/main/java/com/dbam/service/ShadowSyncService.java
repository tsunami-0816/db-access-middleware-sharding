package com.dbam.service;

import com.dbam.config.DbamPools;
import com.dbam.config.TimingDataSource;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 影子库同步（D-14 / C07）：生产写成功后同线程把同一行写入 shadow_db.t_order_{n}（同 id，sync_time=NOW(3)）。
 *  - INSERT t_order：读回主库该行 → 影子表 INSERT ... ON DUPLICATE KEY UPDATE（幂等）；
 *  - UPDATE / DELETE：按 id 重新读主库该行 → 影子 UPSERT / 删除；
 *  - 影子写失败：不抛错、不影响主写；写一条 t_sql_audit status=SHADOW_FAIL 并记 ERROR 日志。
 *
 * Q-010 修复（2026-12-26）：主库读回不再走 @Primary 的 ShardingSphere 组合数据源
 * （逻辑表 t_order 的「WHERE user_id = ? AND order_no = ?」与「WHERE id = ?」经组合数据源会抛
 *  BadSqlGrammarException，影子同步恒失败），改为经 DbamPools 取物理主库直查物理分表：
 *  user_id % 4 ∈ {0,1} → m0（ds_a）.t_order_{n}；user_id % 4 ∈ {2,3} → m1（ds_b）.t_order_{n}。
 */
@Service
public class ShadowSyncService {
    private static final Logger log = LoggerFactory.getLogger(ShadowSyncService.class);
    private static final Pattern INSERT_HEAD = Pattern.compile("(?is)\\binsert\\s+into\\s+[`\\w.]+\\s*\\(([^)]*)\\)\\s*values\\s*\\(([^)]*)\\)");
    private static final Pattern ID_EQ = Pattern.compile("(?i)\\bid\\s*=\\s*\\?");

    private final JdbcTemplate shadowJdbc;
    private final AuditService auditService;
    private final boolean enabled;
    /** 物理主库（底层 HikariDataSource，不经 TimingDataSource 包装器 → 不污染 PoolWaitContext / 路由统计） */
    private final JdbcTemplate m0Jdbc;
    private final JdbcTemplate m1Jdbc;

    public ShadowSyncService(DbamPools pools,
                             @Qualifier("shadowJdbc") JdbcTemplate shadowJdbc,
                             AuditService auditService,
                             @Value("${dbam.shadow.sync-enabled:true}") boolean enabled) {
        this.shadowJdbc = shadowJdbc;
        this.auditService = auditService;
        this.enabled = enabled;
        this.m0Jdbc = physical(pools, "m0");
        this.m1Jdbc = physical(pools, "m1");
    }

    private static JdbcTemplate physical(DbamPools pools, String name) {
        TimingDataSource ds = pools == null ? null : pools.get(name);
        return ds == null ? null : new JdbcTemplate(ds.delegate());
    }

    public void afterWrite(String sqlType, String sql, List<Object> params) {
        if (!enabled) {
            return;
        }
        long t0 = System.nanoTime();
        try {
            if ("INSERT".equals(sqlType)) {
                Object orderNo = insertColumn(sql, params, "order_no");
                Object userId = insertColumn(sql, params, "user_id");
                if (orderNo != null && userId instanceof Number n) {
                    upsertByOrderNo(orderNo.toString(), n.longValue());
                }
            } else if ("UPDATE".equals(sqlType) || "DELETE".equals(sqlType)) {
                Long id = whereIdParam(sql, params);
                if (id != null) {
                    if ("DELETE".equals(sqlType)) {
                        deleteById(id);
                    } else {
                        Map<String, Object> row = findById(id);
                        if (row != null) {
                            upsertRow(row);
                        }
                    }
                }
            }
            log.info("[SHADOW] sync ok type={} costMs={}", sqlType, (System.nanoTime() - t0) / 1_000_000L);
        } catch (Exception ex) {
            log.error("[SHADOW] sync fail (主写不受影响): {}", ex.toString());
            AuditService.AuditRecord r = new AuditService.AuditRecord();
            r.traceId = com.dbam.common.TraceContext.get();
            r.operator = "system";
            r.role = "system";
            r.sqlType = sqlType;
            r.sqlDigest = com.dbam.common.SqlDigest.digest(sql);
            r.elapsedMs = (int) ((System.nanoTime() - t0) / 1_000_000L);
            r.status = "SHADOW_FAIL";
            r.errorCode = "SHADOW_FAIL";
            auditService.record(r);
        }
    }

    private void upsertByOrderNo(String orderNo, long userId) {
        int n = (int) Math.floorMod(userId, 4L);
        JdbcTemplate jdbc = n < 2 ? m0Jdbc : m1Jdbc;
        if (jdbc == null) {
            throw new IllegalStateException("物理主库数据源缺失: " + (n < 2 ? "m0" : "m1"));
        }
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT * FROM t_order_" + n + " WHERE user_id = ? AND order_no = ?", userId, orderNo);
        if (rows.isEmpty()) {
            return;
        }
        upsertRow(rows.get(0));
    }

    /** 按主键 id 扫 4 张物理分表（UPDATE / DELETE 路径拿不到分片键 user_id） */
    private Map<String, Object> findById(long id) {
        for (int n = 0; n < 4; n++) {
            JdbcTemplate jdbc = n < 2 ? m0Jdbc : m1Jdbc;
            if (jdbc == null) {
                continue;
            }
            List<Map<String, Object>> rows = jdbc.queryForList("SELECT * FROM t_order_" + n + " WHERE id = ?", id);
            if (!rows.isEmpty()) {
                return rows.get(0);
            }
        }
        return null;
    }

    private void upsertRow(Map<String, Object> row) {
        long userId = ((Number) row.get("user_id")).longValue();
        int n = (int) Math.floorMod(userId, 4L);
        shadowJdbc.update("INSERT INTO t_order_" + n + "(id, order_no, event_id, user_id, amount, status, sku, qty, remark, shadow, created_at, updated_at, sync_time) "
                        + "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NOW(3)) "
                        + "ON DUPLICATE KEY UPDATE amount=VALUES(amount), status=VALUES(status), sku=VALUES(sku), qty=VALUES(qty), remark=VALUES(remark), sync_time=NOW(3)",
                row.get("id"), row.get("order_no"), row.get("event_id"), row.get("user_id"), row.get("amount"), row.get("status"),
                row.get("sku"), row.get("qty"), row.get("remark"), row.get("shadow"), row.get("created_at"), row.get("updated_at"));
    }

    private void deleteById(long id) {
        for (int n = 0; n < 4; n++) {
            shadowJdbc.update("DELETE FROM t_order_" + n + " WHERE id = ?", id);
        }
    }

    private static Object insertColumn(String sql, List<Object> params, String colName) {
        Matcher m = INSERT_HEAD.matcher(sql);
        if (!m.find()) {
            return null;
        }
        String[] cols = m.group(1).split(",");
        String[] vals = m.group(2).split(",");
        int placeholder = 0;
        for (int i = 0; i < cols.length && i < vals.length; i++) {
            String v = vals[i].trim();
            Object val;
            if ("?".equals(v)) {
                val = (params != null && placeholder < params.size()) ? params.get(placeholder) : null;
                placeholder++;
            } else {
                val = v.replace("'", "");
            }
            if (cols[i].replace("`", "").trim().toLowerCase(Locale.ROOT).equals(colName)) {
                return val;
            }
        }
        return null;
    }

    private static Long whereIdParam(String sql, List<Object> params) {
        Matcher m = ID_EQ.matcher(sql);
        if (!m.find() || params == null) {
            return null;
        }
        int idx = 0;
        for (int i = 0; i < m.start(); i++) {
            if (sql.charAt(i) == '?') {
                idx++;
            }
        }
        if (idx >= params.size()) {
            return null;
        }
        Object v = params.get(idx);
        if (v instanceof Number num) {
            return num.longValue();
        }
        try {
            return Long.parseLong(String.valueOf(v));
        } catch (NumberFormatException ex) {
            return null;
        }
    }
}