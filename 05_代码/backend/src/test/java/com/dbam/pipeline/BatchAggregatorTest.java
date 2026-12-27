package com.dbam.pipeline;

import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.jdbc.core.namedparam.SqlParameterSource;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.Acknowledgment;

import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.contains;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;

/**
 * BatchAggregatorTest（5.5 评审 P1-2 返修回归）：ack 必须跟批走——
 * 写失败不 ack、下一批成功也不误 ack 旧批；失败重试超过上限 → DLT + t_dlq 后才 ack；@PreDestroy 尽力 flush 余量。
 */
class BatchAggregatorTest {

    /** 可控失败的 writer：failRemaining &gt; 0 时每次 writeAll 抛异常。 */
    static class FlakyWriter extends IdempotentOrderWriter {
        int failRemaining;
        int calls;

        FlakyWriter(int failRemaining) {
            super(null);
            this.failRemaining = failRemaining;
        }

        @Override
        public WriteResult writeAll(List<OrderEvent> events) {
            calls++;
            if (failRemaining > 0) {
                failRemaining--;
                throw new IllegalStateException("db down (simulated)");
            }
            WriteResult r = new WriteResult();
            r.inserted = events.size();
            return r;
        }
    }

    static class CountingAck implements Acknowledgment {
        final AtomicInteger calls = new AtomicInteger();

        @Override
        public void acknowledge() {
            calls.incrementAndGet();
        }
    }

    private static OrderEvent evt(String eventId) {
        OrderEvent e = new OrderEvent();
        e.eventId = eventId;
        e.userId = 1001L;
        e.orderNo = "NO-" + eventId;
        e.amount = 9.9;
        e.status = "PAID";
        e.sku = "SKU-1";
        e.qty = 1;
        return e;
    }

    @SuppressWarnings("unchecked")
    private static BatchAggregator newAgg(FlakyWriter writer, PipelineMetricsRegistry metrics,
                                          KafkaTemplate<String, String> kt, NamedParameterJdbcTemplate jdbc, int maxRetries) {
        // flushIntervalMs=0 → 不做退避等待（单测同步推进）
        return new BatchAggregator(writer, metrics, kt, jdbc, "order_events.DLT", 0L, 200L, maxRetries);
    }

    @Test
    @SuppressWarnings("unchecked")
    void failedBatchIsNotAckedByNextSuccessfulFlush() {
        FlakyWriter writer = new FlakyWriter(1); // 第一次写失败，之后成功
        PipelineMetricsRegistry metrics = new PipelineMetricsRegistry();
        KafkaTemplate<String, String> kt = mock(KafkaTemplate.class);
        NamedParameterJdbcTemplate jdbc = mock(NamedParameterJdbcTemplate.class);
        BatchAggregator agg = newAgg(writer, metrics, kt, jdbc, 3);

        CountingAck ack1 = new CountingAck();
        agg.add(List.of(evt("e1"), evt("e2")), ack1);
        assertEquals(0, agg.flushNow(), "第一次写失败，不写出");
        assertEquals(0, ack1.calls.get(), "失败批绝不能 ack");
        assertEquals(2, agg.pendingSize(), "失败批留在缓冲里等重试");

        CountingAck ack2 = new CountingAck();
        agg.add(List.of(evt("e3")), ack2);
        assertEquals(3, agg.flushNow(), "重试成功：失败批 2 条 + 新批 1 条一起写出");
        assertEquals(1, ack1.calls.get(), "失败批写成功后才 ack");
        assertEquals(1, ack2.calls.get());
        assertEquals(0, agg.pendingSize());
        assertEquals(2, writer.calls, "写失败 1 次 + 重试成功 1 次");
    }

    @Test
    @SuppressWarnings("unchecked")
    void retriesExhaustedGoesDeadLetterThenAck() {
        FlakyWriter writer = new FlakyWriter(100); // 永远失败
        PipelineMetricsRegistry metrics = new PipelineMetricsRegistry();
        KafkaTemplate<String, String> kt = mock(KafkaTemplate.class);
        NamedParameterJdbcTemplate jdbc = mock(NamedParameterJdbcTemplate.class);
        BatchAggregator agg = newAgg(writer, metrics, kt, jdbc, 2); // 最多重试 2 次 → 第 3 次失败转死信

        CountingAck ack = new CountingAck();
        agg.add(List.of(evt("e1"), evt("e2")), ack);
        assertEquals(0, agg.flushNow()); // 失败 1
        assertEquals(0, ack.calls.get());
        assertEquals(2, agg.pendingSize());
        assertEquals(0, agg.flushNow()); // 失败 2
        assertEquals(0, ack.calls.get());
        assertEquals(2, agg.pendingSize());
        assertEquals(0, agg.flushNow()); // 失败 3 → 超上限 → DLT + t_dlq + ack
        assertEquals(1, ack.calls.get(), "转死信后才 ack 该批");
        assertEquals(0, agg.pendingSize());

        verify(kt, times(2)).send(eq("order_events.DLT"), anyString(), anyString());
        verify(jdbc, times(2)).update(contains("t_dlq"), any(SqlParameterSource.class));
        assertEquals(2L, metrics.snapshot().get("dlqCount"));
        assertEquals(6L, metrics.snapshot().get("failedTotal"), "2 条事件 × 3 次失败尝试 = 6");
    }

    @Test
    @SuppressWarnings("unchecked")
    void preDestroyFlushesRemainder() {
        FlakyWriter writer = new FlakyWriter(0);
        PipelineMetricsRegistry metrics = new PipelineMetricsRegistry();
        KafkaTemplate<String, String> kt = mock(KafkaTemplate.class);
        NamedParameterJdbcTemplate jdbc = mock(NamedParameterJdbcTemplate.class);
        BatchAggregator agg = newAgg(writer, metrics, kt, jdbc, 3);

        CountingAck ack = new CountingAck();
        agg.add(List.of(evt("e1")), ack);
        assertEquals(1, agg.pendingSize());
        agg.stop(); // @PreDestroy：先 flush 余量再关
        assertEquals(1, ack.calls.get());
        assertEquals(0, agg.pendingSize());
    }
}