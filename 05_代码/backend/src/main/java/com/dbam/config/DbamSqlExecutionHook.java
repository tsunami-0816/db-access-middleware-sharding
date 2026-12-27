package com.dbam.config;

import com.dbam.common.PoolWaitContext;
import org.apache.shardingsphere.infra.database.core.connector.ConnectionProperties;
import org.apache.shardingsphere.infra.executor.sql.hook.SQLExecutionHook;

import java.util.List;

/**
 * ShardingSphere SQLExecutionHook 实现（D-11 / D-08）：SQL 真正发到哪个物理数据源（m0/s0/m1/s1），
 * 就把数据源名追加到当前线程 PoolWaitContext.usedDataSources —— 给 RouteStatsCollector 做真实路由计数、
 * 给 hitShards 校验做旁证。SPI 注册见 META-INF/services/org.apache.shardingsphere.infra.executor.sql.hook.SQLExecutionHook。
 */
public class DbamSqlExecutionHook implements SQLExecutionHook {
    @Override
    public void start(String dataSourceName, String sql, List<Object> params, ConnectionProperties props, boolean isTrunkThread) {
        PoolWaitContext.State st = PoolWaitContext.current();
        if (st.active && dataSourceName != null) {
            st.usedDataSources.add(dataSourceName);
        }
    }

    @Override
    public void finishSuccess() {
    }

    @Override
    public void finishFailure(Exception cause) {
    }
}