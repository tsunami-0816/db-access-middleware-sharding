package com.dbam.pipeline;

import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 数据管道指标（D-46 / C20）：consumeRate（近 10s 滑窗条/秒）、lag、failureRate、dlqCount、
 * batchSize、backpressure、producedTotal、insertedTotal、duplicateSkipped、failedTotal。
 * 2026-12-26 白天40 轮增补 consumedTotal（累计消费条数，含坏事件）：演练脚本 pipeline_drill.py 靠它算 consumed 增量，
 * 原 snapshot 只拿 consumedTotal 算 failureRate 不外露 → drill 恒 consumed=0（假 FAIL，Q-014）。属增补字段，不删不改既有 10 项。
 */
@Component
public class PipelineMetricsRegistry {
    private final AtomicLong consumedTotal = new AtomicLong();
    private final AtomicLong insertedTotal = new AtomicLong();
    private final AtomicLong duplicateSkipped = new AtomicLong();
    private final AtomicLong failedTotal = new AtomicLong();
    private final AtomicLong dlqCount = new AtomicLong();
    private final AtomicLong lag = new AtomicLong();
    private final AtomicLong producedTotal = new AtomicLong();
    private final AtomicInteger batchSize = new AtomicInteger(200);
    private final AtomicBoolean backpressure = new AtomicBoolean(false);

    /** 10 个 1 秒桶的环形计数（近 10s 消费速率） */
    private final long[] buckets = new long[10];
    private int currentBucket = -1;
    private long currentSecond = -1;

    public synchronized void recordConsumed(int n) {
        consumedTotal.addAndGet(n);
        long sec = System.currentTimeMillis() / 1000L;
        int idx = (int) (sec % 10);
        if (sec != currentSecond) {
            if (currentBucket >= 0 && currentBucket != idx) {
                // 跨秒：清掉被覆盖的桶
                buckets[idx] = 0;
            }
            if (currentSecond >= 0 && sec - currentSecond >= 10) {
                for (int i = 0; i < buckets.length; i++) {
                    buckets[i] = 0;
                }
            }
            currentSecond = sec;
            currentBucket = idx;
        }
        buckets[idx] += n;
    }

    public void recordInserted(int n) {
        insertedTotal.addAndGet(n);
    }

    public void recordDuplicate(int n) {
        duplicateSkipped.addAndGet(n);
    }

    public void recordFailed(int n) {
        failedTotal.addAndGet(n);
    }

    public void recordDlq() {
        dlqCount.incrementAndGet();
    }

    public void setDlqCount(long n) {
        dlqCount.set(n);
    }

    public void recordProduced(long n) {
        producedTotal.addAndGet(n);
    }

    public void setLag(long v) {
        lag.set(v);
    }

    public long lag() {
        return lag.get();
    }

    public int batchSize() {
        return batchSize.get();
    }

    public void setBatchSize(int n) {
        batchSize.set(n);
    }

    public boolean backpressure() {
        return backpressure.get();
    }

    public void setBackpressure(boolean b) {
        backpressure.set(b);
    }

    public long dlqCount() {
        return dlqCount.get();
    }

    public long insertedTotal() {
        return insertedTotal.get();
    }

    public long duplicateSkipped() {
        return duplicateSkipped.get();
    }

    public long failedTotal() {
        return failedTotal.get();
    }

    public long consumedTotal() {
        return consumedTotal.get();
    }

    public synchronized double consumeRate() {
        long sum = 0;
        for (long b : buckets) {
            sum += b;
        }
        return Math.round(sum / 10.0 * 100.0) / 100.0;
    }

    public Map<String, Object> snapshot() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("consumeRate", consumeRate());
        m.put("lag", lag.get());
        m.put("failureRate", consumedTotal.get() == 0 ? 0.0 : Math.round(failedTotal.get() * 10000.0 / consumedTotal.get()) / 10000.0);
        m.put("dlqCount", dlqCount.get());
        m.put("batchSize", batchSize.get());
        m.put("backpressure", backpressure.get());
        m.put("producedTotal", producedTotal.get());
        m.put("insertedTotal", insertedTotal.get());
        m.put("duplicateSkipped", duplicateSkipped.get());
        m.put("failedTotal", failedTotal.get());
        m.put("consumedTotal", consumedTotal.get());
        return m;
    }
}