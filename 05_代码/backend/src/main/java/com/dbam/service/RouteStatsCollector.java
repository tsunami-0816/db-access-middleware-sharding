package com.dbam.service;

import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 读写路由计数（D-11）：由 SqlExecuteAppService 按「实际命中数据源（SQLExecutionHook 记录）＋是否 HINT/降级」累加，
 * 通过 /api/meta/routes 的 rwStats 暴露。
 */
@Component
public class RouteStatsCollector {
    private final AtomicLong readSlaveOk = new AtomicLong();
    private final AtomicLong readMasterHint = new AtomicLong();
    private final AtomicLong writeMaster = new AtomicLong();
    private final AtomicLong readFallbackMaster = new AtomicLong();

    public void record(SqlInfoHolder info) {
        switch (info.kind) {
            case "READ_SLAVE" -> readSlaveOk.incrementAndGet();
            case "READ_MASTER_HINT" -> readMasterHint.incrementAndGet();
            case "READ_FALLBACK_MASTER" -> readFallbackMaster.incrementAndGet();
            case "WRITE_MASTER" -> writeMaster.incrementAndGet();
            default -> {
            }
        }
    }

    public Map<String, Long> snapshot() {
        Map<String, Long> m = new LinkedHashMap<>();
        m.put("readSlaveOk", readSlaveOk.get());
        m.put("readMasterHint", readMasterHint.get());
        m.put("writeMaster", writeMaster.get());
        m.put("readFallbackMaster", readFallbackMaster.get());
        return m;
    }

    public void reset() {
        readSlaveOk.set(0);
        readMasterHint.set(0);
        writeMaster.set(0);
        readFallbackMaster.set(0);
    }

    public long readFallbackMaster() {
        return readFallbackMaster.get();
    }

    public static class SqlInfoHolder {
        public String kind;

        public SqlInfoHolder(String kind) {
            this.kind = kind;
        }
    }
}