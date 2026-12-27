package com.dbam.web;

import com.dbam.common.ApiResponse;
import com.dbam.config.DbamPools;
import com.dbam.config.TimingDataSource;
import com.dbam.web.annotation.PublicEndpoint;
import org.apache.kafka.clients.admin.AdminClient;
import org.apache.kafka.clients.admin.AdminClientConfig;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.connection.RedisConnection;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import java.lang.management.ManagementFactory;
import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/**
 * 接口 13：GET /api/health · GET /api/health/datasources（D-17 / D-65 / C01、C25，免鉴权仅本机）——
 * 4 MySQL（SELECT 1）+ Redis（PING）+ Kafka（describeCluster）+ app uptime 聚合。
 */
@RestController
@PublicEndpoint
public class HealthController {
    private static final String[] NAMES = {"m0", "s0", "m1", "s1"};
    private static final String[] ROLES = {"master", "slave", "master", "slave"};

    private final DbamPools pools;
    private final StringRedisTemplate redis;
    private final String kafkaBrokers;
    private final int m0;
    private final int m1;
    private final int s0;
    private final int s1;

    public HealthController(DbamPools pools, StringRedisTemplate redis,
                            @Value("${spring.kafka.bootstrap-servers:127.0.0.1:9092}") String kafkaBrokers,
                            @Value("${dbam.db.ports.m0:3311}") int m0,
                            @Value("${dbam.db.ports.m1:3312}") int m1,
                            @Value("${dbam.db.ports.s0:3313}") int s0,
                            @Value("${dbam.db.ports.s1:3314}") int s1) {
        this.pools = pools;
        this.redis = redis;
        this.kafkaBrokers = kafkaBrokers;
        this.m0 = m0;
        this.m1 = m1;
        this.s0 = s0;
        this.s1 = s1;
    }

    @GetMapping("/api/health")
    public ApiResponse<Map<String, Object>> health() {
        Map<String, Object> components = new LinkedHashMap<>();
        boolean allUp = true;
        int[] ports = {m0, s0, m1, s1};
        for (int i = 0; i < NAMES.length; i++) {
            Map<String, Object> p = probeMysql(NAMES[i], ports[i]);
            components.put("mysql_" + NAMES[i], p);
            allUp = allUp && Boolean.TRUE.equals(p.get("ok"));
        }
        Map<String, Object> r = probeRedis();
        components.put("redis", r);
        allUp = allUp && Boolean.TRUE.equals(r.get("ok"));
        Map<String, Object> k = probeKafka();
        components.put("kafka", k);
        allUp = allUp && Boolean.TRUE.equals(k.get("ok"));
        long uptimeSec = ManagementFactory.getRuntimeMXBean().getUptime() / 1000L;
        Map<String, Object> app = new LinkedHashMap<>();
        app.put("ok", true);
        app.put("uptimeSec", uptimeSec);
        components.put("app", app);

        Map<String, Object> data = new LinkedHashMap<>();
        data.put("status", allUp ? "UP" : "DEGRADED");
        data.put("components", components);
        data.put("appUptimeSec", uptimeSec);
        return ApiResponse.ok(data);
    }

    @GetMapping("/api/health/datasources")
    public ApiResponse<List<Map<String, Object>>> datasources() {
        List<Map<String, Object>> list = new ArrayList<>();
        int[] ports = {m0, s0, m1, s1};
        for (int i = 0; i < NAMES.length; i++) {
            Map<String, Object> p = probeMysql(NAMES[i], ports[i]);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("name", NAMES[i]);
            row.put("role", ROLES[i]);
            row.put("port", ports[i]);
            row.put("ok", p.get("ok"));
            row.put("latencyMs", p.get("latencyMs"));
            if (p.containsKey("error")) {
                row.put("error", p.get("error"));
            }
            list.add(row);
        }
        Map<String, Object> r = probeRedis();
        Map<String, Object> rr = new LinkedHashMap<>();
        rr.put("name", "redis");
        rr.put("role", "cache");
        rr.put("ok", r.get("ok"));
        rr.put("latencyMs", r.get("latencyMs"));
        list.add(rr);
        Map<String, Object> k = probeKafka();
        Map<String, Object> kr = new LinkedHashMap<>();
        kr.put("name", "kafka");
        kr.put("role", "broker");
        kr.put("ok", k.get("ok"));
        kr.put("latencyMs", k.get("latencyMs"));
        list.add(kr);
        return ApiResponse.ok(list);
    }

    private Map<String, Object> probeMysql(String name, int port) {
        long t0 = System.nanoTime();
        boolean ok = false;
        String error = null;
        try {
            TimingDataSource ds = pools.get(name);
            if (ds == null) {
                error = "pool not registered";
            } else {
                try (Connection c = ds.getConnection(); Statement st = c.createStatement(); ResultSet rs = st.executeQuery("SELECT 1")) {
                    ok = rs.next();
                }
            }
        } catch (Exception ex) {
            error = ex.getClass().getSimpleName() + ": " + ex.getMessage();
        }
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("ok", ok);
        p.put("latencyMs", ms);
        p.put("port", port);
        if (error != null) {
            p.put("error", error.length() > 200 ? error.substring(0, 200) : error);
        }
        return p;
    }

    private Map<String, Object> probeRedis() {
        long t0 = System.nanoTime();
        boolean ok = false;
        String error = null;
        RedisConnection rc = null;
        try {
            rc = redis.getConnectionFactory().getConnection();
            ok = "PONG".equalsIgnoreCase(rc.ping());
        } catch (Exception ex) {
            error = ex.getClass().getSimpleName() + ": " + ex.getMessage();
        } finally {
            if (rc != null) {
                try {
                    rc.close();
                } catch (Exception ignored) {
                    // 关闭忽略
                }
            }
        }
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("ok", ok);
        p.put("latencyMs", ms);
        if (error != null) {
            p.put("error", error.length() > 200 ? error.substring(0, 200) : error);
        }
        return p;
    }

    private Map<String, Object> probeKafka() {
        long t0 = System.nanoTime();
        boolean ok = false;
        String error = null;
        Map<String, Object> cfg = new HashMap<>();
        cfg.put(AdminClientConfig.BOOTSTRAP_SERVERS_CONFIG, kafkaBrokers);
        cfg.put(AdminClientConfig.REQUEST_TIMEOUT_MS_CONFIG, 2000);
        cfg.put(AdminClientConfig.DEFAULT_API_TIMEOUT_MS_CONFIG, 2000);
        try (AdminClient client = AdminClient.create(cfg)) {
            String clusterId = client.describeCluster().clusterId().get(2, TimeUnit.SECONDS);
            ok = clusterId != null && !clusterId.isBlank();
        } catch (Exception ex) {
            error = ex.getClass().getSimpleName() + ": " + ex.getMessage();
        }
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("ok", ok);
        p.put("latencyMs", ms);
        if (error != null) {
            p.put("error", error.length() > 200 ? error.substring(0, 200) : error);
        }
        return p;
    }
}