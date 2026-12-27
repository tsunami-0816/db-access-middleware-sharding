package com.dbam.pipeline;

import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.function.Function;

/**
 * 幂等写入（D-42 / T-18）：t_order.event_id 唯一键 uk_event_id +
 * INSERT ... ON DUPLICATE KEY UPDATE id = id（影响行 0 = 重复 eventId 跳过，计入 duplicateSkipped）。
 * id 列由 ShardingSphere SNOWFLAKE 主键生成器补（SQL 不写 id）。
 */
@Service
public class IdempotentOrderWriter {
    private static final String INSERT_SQL = "INSERT INTO t_order(order_no, event_id, user_id, amount, status, sku, qty, created_at) "
            + "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON DUPLICATE KEY UPDATE id = id";
    private static final DateTimeFormatter TS = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss");

    private final JdbcTemplate jdbc;

    // Q-013：必须显式 @Qualifier("shardingJdbc")。容器里有 shadowJdbc（JdbcTemplate）时 Boot 的 jdbcTemplate 自动配置退让，
    // 不加限定会注入 shadowJdbc（连 s1:3314 shadow_db）→ 写 t_order 报 Table 'shadow_db.t_order' doesn't exist。
    public IdempotentOrderWriter(@Qualifier("shardingJdbc") JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public static class WriteResult {
        public int inserted;
        public int duplicateSkipped;
    }

    public WriteResult writeAll(List<OrderEvent> events) {
        return writeAll(events, this::insertOne);
    }

    /** 可注入 inserter 的版本（单测用，不依赖数据库）；inserter 返回 MySQL 影响行数（1=新增，0=重复）。 */
    public WriteResult writeAll(List<OrderEvent> events, Function<OrderEvent, Integer> inserter) {
        WriteResult r = new WriteResult();
        for (OrderEvent e : events) {
            int affected = inserter.apply(e);
            if (affected > 0) {
                r.inserted += 1;
            } else {
                r.duplicateSkipped += 1;
            }
        }
        return r;
    }

    private Integer insertOne(OrderEvent e) {
        Timestamp created = parseCreatedAt(e.createdAt);
        return jdbc.update(INSERT_SQL, e.orderNo, e.eventId, e.userId, e.amount == null ? 0.0 : e.amount,
                e.status == null ? "CREATED" : e.status, e.sku, e.qty == null ? 1 : e.qty, created);
    }

    static Timestamp parseCreatedAt(String s) {
        if (s == null || s.isBlank()) {
            return Timestamp.valueOf(LocalDateTime.now());
        }
        try {
            return Timestamp.valueOf(LocalDateTime.parse(s.length() > 19 ? s.substring(0, 19) : s, TS));
        } catch (Exception ex) {
            return Timestamp.valueOf(LocalDateTime.now());
        }
    }
}