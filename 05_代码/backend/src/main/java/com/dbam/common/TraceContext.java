package com.dbam.common;

import org.slf4j.MDC;

/** traceId 上下文：TraceIdFilter 设 MDC，日志 %X{traceId} 输出，可全链 grep（D-20 / D-61）。 */
public final class TraceContext {
    private static final ThreadLocal<String> TRACE = new ThreadLocal<>();

    private TraceContext() {
    }

    public static void set(String traceId) {
        TRACE.set(traceId);
        MDC.put("traceId", traceId);
    }

    public static String get() {
        return TRACE.get();
    }

    public static String getOrNew() {
        String t = TRACE.get();
        return t == null ? java.util.UUID.randomUUID().toString() : t;
    }

    public static void clear() {
        TRACE.remove();
        MDC.remove("traceId");
    }
}