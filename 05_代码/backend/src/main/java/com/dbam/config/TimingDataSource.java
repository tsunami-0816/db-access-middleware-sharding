package com.dbam.config;

import com.dbam.common.PoolWaitContext;

import javax.sql.DataSource;
import java.io.PrintWriter;
import java.sql.Connection;
import java.sql.SQLException;
import java.sql.SQLFeatureNotSupportedException;
import java.util.logging.Logger;

/**
 * 数据源包装器（D-50 / P1-2）：包在真实 HikariDataSource 外层，
 * 在 getConnection() 前后用 nanoTime 计时，把「本次取得连接的等待毫秒」与数据源名写入 PoolWaitContext，
 * 供 SlowSqlRecorder 落 t_slow_sql.pool_wait_ms、RouteStatsCollector 判断命中的物理数据源。
 * 说明：ShardingSphere-JDBC 5.4 会在本包装器之上再建自己的连接池，因此这里只在「新建物理连接」时产生等待；
 * 无竞争时为 0（字段有值）。Hikari 指标 /actuator/metrics/hikaricp.* / 连接池 side 通过 HikariDataSource 自身暴露。
 */
public class TimingDataSource implements DataSource {
    private final String name;
    private final DataSource delegate;

    public TimingDataSource(String name, DataSource delegate) {
        this.name = name;
        this.delegate = delegate;
    }

    public String name() {
        return name;
    }

    public DataSource delegate() {
        return delegate;
    }

    @Override
    public Connection getConnection() throws SQLException {
        long t0 = System.nanoTime();
        Connection conn = delegate.getConnection();
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        PoolWaitContext.State st = PoolWaitContext.current();
        if (st.active) {
            st.poolWaitMs = ms;
            st.usedDataSources.add(name);
        }
        return conn;
    }

    @Override
    public Connection getConnection(String username, String password) throws SQLException {
        long t0 = System.nanoTime();
        Connection conn = delegate.getConnection(username, password);
        long ms = (System.nanoTime() - t0) / 1_000_000L;
        PoolWaitContext.State st = PoolWaitContext.current();
        if (st.active) {
            st.poolWaitMs = ms;
            st.usedDataSources.add(name);
        }
        return conn;
    }

    @Override
    public PrintWriter getLogWriter() throws SQLException {
        return delegate.getLogWriter();
    }

    @Override
    public void setLogWriter(PrintWriter out) throws SQLException {
        delegate.setLogWriter(out);
    }

    @Override
    public void setLoginTimeout(int seconds) throws SQLException {
        delegate.setLoginTimeout(seconds);
    }

    @Override
    public int getLoginTimeout() throws SQLException {
        return delegate.getLoginTimeout();
    }

    @Override
    public Logger getParentLogger() throws SQLFeatureNotSupportedException {
        return delegate.getParentLogger();
    }

    @Override
    public <T> T unwrap(Class<T> iface) throws SQLException {
        return delegate.unwrap(iface);
    }

    @Override
    public boolean isWrapperFor(Class<?> iface) throws SQLException {
        return delegate.isWrapperFor(iface);
    }
}