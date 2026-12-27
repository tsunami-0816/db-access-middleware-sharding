package com.dbam.service;

import com.dbam.config.DbamPools;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 元数据接口数据（D-28 · D-08）：/api/meta/tables、/api/meta/shards、/api/meta/routes。
 */
@Service
public class MetaService {
    private final DbamPools pools;
    private final RouteStatsCollector stats;
    private final boolean shadowRuleEnabled;
    private final int m0;
    private final int m1;
    private final int s0;
    private final int s1;

    public MetaService(DbamPools pools, RouteStatsCollector stats,
                       @Value("${dbam.shadow.rule-enabled:false}") boolean shadowRuleEnabled,
                       @Value("${dbam.db.ports.m0:3311}") int m0,
                       @Value("${dbam.db.ports.m1:3312}") int m1,
                       @Value("${dbam.db.ports.s0:3313}") int s0,
                       @Value("${dbam.db.ports.s1:3314}") int s1) {
        this.pools = pools;
        this.stats = stats;
        this.shadowRuleEnabled = shadowRuleEnabled;
        this.m0 = m0;
        this.m1 = m1;
        this.s0 = s0;
        this.s1 = s1;
    }

    public Map<String, Object> tables() {
        List<Map<String, Object>> logic = new ArrayList<>();
        for (String t : new String[]{"t_order", "t_order_item"}) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("name", t);
            m.put("shardingColumn", "user_id");
            m.put("shardingRule", "user_id % 4 → " + t + "_{0..3}");
            m.put("actualNodes", List.of("ds_a." + t + "_0", "ds_a." + t + "_1", "ds_b." + t + "_2", "ds_b." + t + "_3"));
            m.put("shadowEnabled", shadowRuleEnabled);
            logic.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("logicTables", logic);
        out.put("auditTables", List.of("t_sql_audit", "t_slow_sql", "t_dlq"));
        return out;
    }

    public Map<String, Object> shards() {
        List<Map<String, Object>> list = new ArrayList<>();
        for (int n = 0; n < 4; n++) {
            String inst = n <= 1 ? "m0" : "m1";
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("shard", (n <= 1 ? "ds_a" : "ds_b") + ".t_order_" + n);
            m.put("instance", inst + ":" + (n <= 1 ? m0 : m1));
            m.put("role", "master");
            long rows = -1;
            try {
                JdbcTemplate jt = new JdbcTemplate(pools.get(inst));
                // SAST 复核说明：n 是上面 for 循环的 int 下标（0..3），不是外部输入；拼出的表名只可能是 t_order_0..3
                String sql = "SELECT COUNT(*) FROM t_order_" + n;
                Number c = jt.queryForObject(sql, Long.class);
                rows = c == null ? 0 : c.longValue();
            } catch (Exception ex) {
                m.put("error", ex.getMessage());
            }
            m.put("rows", rows);
            list.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("shards", list);
        return out;
    }

    public Map<String, Object> routes() {
        List<Map<String, Object>> rules = new ArrayList<>();
        rules.add(rule("SELECT 带 user_id", "单分片 → ds_a/ds_b 对应 t_order_n（user_id % 4）", "rw → s0/s1（读从库）"));
        rules.add(rule("SELECT 带 /* HINT: master */", "单分片 / 全路由不变，强制主库", "m0/m1（写库）"));
        rules.add(rule("SELECT 无 user_id（COUNT/SUM/ORDER BY）", "全路由 4 片 → 内存归并", "rw → s0/s1"));
        rules.add(rule("INSERT / UPDATE / DELETE 带 user_id", "单分片 → 对应 t_order_n", "m0/m1（写主库）"));
        rules.add(rule("INSERT 走 SNOWFLAKE 主键", "id 列由 ShardingSphere 生成", "m0/m1"));
        rules.add(rule("t_order ⨝ t_order_item（同 user_id）", "绑定表 → 同分片单路由（无笛卡尔）", "rw → s0/s1 或 m0/m1"));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("rules", rules);
        out.put("rwStats", stats.snapshot());
        out.put("ports", Map.of("m0", m0, "m1", m1, "s0", s0, "s1", s1));
        return out;
    }

    private static Map<String, Object> rule(String type, String route, String ds) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("sqlType", type);
        m.put("route", route);
        m.put("datasource", ds);
        return m;
    }
}