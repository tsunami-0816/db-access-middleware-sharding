package com.dbam.config;

import jakarta.annotation.PreDestroy;

import java.util.LinkedHashMap;
import java.util.Map;

/** 4 个真实数据源包装器注册表（m0/s0/m1/s1，可选 shadow），供健康检查与探活使用（D-17 / D-65）。 */
public class DbamPools {
    private final Map<String, TimingDataSource> pools = new LinkedHashMap<>();

    public void add(String name, TimingDataSource ds) {
        pools.put(name, ds);
    }

    public Map<String, TimingDataSource> all() {
        return pools;
    }

    public TimingDataSource get(String name) {
        return pools.get(name);
    }

    @PreDestroy
    public void close() {
        for (TimingDataSource ds : pools.values()) {
            try {
                if (ds.delegate() instanceof AutoCloseable ac) {
                    ac.close();
                }
            } catch (Exception ignored) {
                // 关闭阶段忽略
            }
        }
    }
}