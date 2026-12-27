package com.dbam.common;

import java.util.ArrayList;
import java.util.List;

/**
 * 线程级「本次执行观测上下文」（D-48 / D-50 / P1-2）：
 * TimingDataSource 在 getConnection() 时把等待毫秒与数据源名记进这里，
 * SqlExecuteAppService 在执行前 begin()、inally end()，供 SlowSqlRecorder 取 pool_wait_ms、
 * 供 RouteStatsCollector 判断实际命中的物理数据源。
 */
public final class PoolWaitContext {
    private static final ThreadLocal<State> HOLDER = ThreadLocal.withInitial(State::new);

    private PoolWaitContext() {
    }

    public static final class State {
        public boolean active;
        public long poolWaitMs = -1;
        public final List<String> usedDataSources = new ArrayList<>();
    }

    public static void begin() {
        State s = new State();
        s.active = true;
        HOLDER.set(s);
    }

    public static State current() {
        return HOLDER.get();
    }

    public static void end() {
        HOLDER.remove();
    }
}