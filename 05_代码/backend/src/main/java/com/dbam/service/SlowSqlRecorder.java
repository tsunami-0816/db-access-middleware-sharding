package com.dbam.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 慢 SQL 记录与查询（D-48 / D-49）：elapsedMs > threshold-ms（默认 100）→ 写 db_audit.t_slow_sql
 * （trace_id, operator, sql_digest, sql_type, hit_shards, elapsed_ms, pool_wait_ms, row_count）。
 * pool_wait_ms 来自 TimingDataSource → PoolWaitContext（P1-2）。
 */
@Service
public class SlowSqlRecorder {
    private static final Logger log = LoggerFactory.getLogger(SlowSqlRecorder.class);

    private final NamedParameterJdbcTemplate auditJdbc;
    private final long thresholdMs;

    public SlowSqlRecorder(@Qualifier("auditJdbc") NamedParameterJdbcTemplate auditJdbc,
                           @Value("${dbam.slow-sql.threshold-ms:100}") long thresholdMs) {
        this.auditJdbc = auditJdbc;
        this.thresholdMs = thresholdMs;
    }

    public long thresholdMs() {
        return thresholdMs;
    }

    public void maybeRecord(String traceId, String operator, String sqlDigest, String sqlType,
                            String hitShards, long elapsedMs, long poolWaitMs, int rowCount) {
        if (elapsedMs <= thresholdMs) {
            return;
        }
        try {
            MapSqlParameterSource p = new MapSqlParameterSource();
            p.addValue("traceId", traceId == null ? "-" : traceId);
            p.addValue("operator", operator);
            p.addValue("sqlDigest", sqlDigest == null ? "" : sqlDigest);
            p.addValue("sqlType", sqlType);
            p.addValue("hitShards", hitShards);
            p.addValue("elapsedMs", (int) Math.min(Integer.MAX_VALUE, elapsedMs));
            p.addValue("poolWaitMs", (int) Math.max(0, poolWaitMs));
            p.addValue("rowCount", rowCount);
            auditJdbc.update("INSERT INTO t_slow_sql(trace_id, operator, sql_digest, sql_type, hit_shards, elapsed_ms, pool_wait_ms, row_count) "
                    + "VALUES (:traceId, :operator, :sqlDigest, :sqlType, :hitShards, :elapsedMs, :poolWaitMs, :rowCount)", p);
        } catch (Exception ex) {
            log.error("[SLOW-SQL] 写 t_slow_sql 失败: {}", ex.toString());
        }
    }

    public Map<String, Object> query(long minMs, int page, int size) {
        int p = Math.max(1, page);
        int s = Math.min(100, Math.max(1, size));
        MapSqlParameterSource params = new MapSqlParameterSource();
        params.addValue("minMs", minMs);
        Object total = auditJdbc.queryForObject("SELECT COUNT(*) FROM t_slow_sql WHERE elapsed_ms >= :minMs", params, Long.class);
        params.addValue("limit", s);
        params.addValue("offset", (p - 1) * s);
        List<Map<String, Object>> rows = auditJdbc.queryForList(
                "SELECT trace_id, operator, sql_digest, sql_type, hit_shards, elapsed_ms, pool_wait_ms, row_count, created_at "
                        + "FROM t_slow_sql WHERE elapsed_ms >= :minMs ORDER BY id DESC LIMIT :limit OFFSET :offset", params);
        List<Map<String, Object>> items = new ArrayList<>();
        for (Map<String, Object> r : rows) {
            Map<String, Object> it = new LinkedHashMap<>();
            it.put("traceId", r.get("trace_id"));
            it.put("operator", r.get("operator"));
            it.put("sqlDigest", r.get("sql_digest"));
            it.put("sqlType", r.get("sql_type"));
            it.put("hitShards", r.get("hit_shards"));
            it.put("elapsedMs", r.get("elapsed_ms"));
            it.put("poolWaitMs", r.get("pool_wait_ms"));
            it.put("rowCount", r.get("row_count"));
            it.put("createdAt", String.valueOf(r.get("created_at")));
            items.add(it);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("total", total == null ? 0L : ((Number) total).longValue());
        out.put("page", p);
        out.put("size", s);
        out.put("items", items);
        return out;
    }
}