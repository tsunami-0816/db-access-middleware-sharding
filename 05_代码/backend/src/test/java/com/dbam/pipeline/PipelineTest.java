package com.dbam.pipeline;

import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** PipelineTest（5 条 · D-40/D-42/D-43/D-46）：幂等写入计数、事件校验、指标快照、失败率、背压字段。 */
class PipelineTest {

    private static OrderEvent evt(String eventId) {
        OrderEvent e = new OrderEvent();
        e.eventId = eventId;
        e.userId = 1001L;
        e.orderNo = "NO-" + eventId;
        e.amount = 99.5;
        e.status = "PAID";
        e.sku = "SKU-1";
        e.qty = 1;
        return e;
    }

    @Test
    void writeAllCountsInsertedAndDuplicates() {
        IdempotentOrderWriter writer = new IdempotentOrderWriter(null);
        List<OrderEvent> events = Arrays.asList(evt("evt-1"), evt("evt-2"), evt("evt-3"));
        // 模拟 MySQL 影响行数：evt-2 重复（0 行），其余新增（1 行）
        IdempotentOrderWriter.WriteResult r = writer.writeAll(events, e -> "evt-2".equals(e.eventId) ? 0 : 1);
        assertEquals(2, r.inserted);
        assertEquals(1, r.duplicateSkipped);
    }

    @Test
    void orderEventValidChecksRequiredFields() {
        assertTrue(evt("evt-1").valid());
        OrderEvent bad = evt("evt-2");
        bad.amount = null;
        assertFalse(bad.valid());
        OrderEvent bad2 = evt("evt-3");
        bad2.orderNo = "";
        assertFalse(bad2.valid());
        assertFalse(new OrderEvent().valid());
    }

    @Test
    void metricsSnapshotHasElevenFields() {
        // 2026-12-26 白天40：增补 consumedTotal（Q-014，演练脚本读它算 consumed 增量）→ 11 个字段
        PipelineMetricsRegistry reg = new PipelineMetricsRegistry();
        Map<String, Object> snap = reg.snapshot();
        for (String k : new String[]{"consumeRate", "lag", "failureRate", "dlqCount", "batchSize", "backpressure",
                "producedTotal", "insertedTotal", "duplicateSkipped", "failedTotal", "consumedTotal"}) {
            assertTrue(snap.containsKey(k), "缺少指标 " + k);
        }
        assertEquals(11, snap.size());
        assertEquals(200, snap.get("batchSize"));
        assertEquals(false, snap.get("backpressure"));
        assertEquals(0L, (Long) snap.get("consumedTotal"));
    }

    @Test
    void failureRateAndCounters() {
        PipelineMetricsRegistry reg = new PipelineMetricsRegistry();
        reg.recordConsumed(10);
        reg.recordFailed(1);
        reg.recordDlq();
        reg.recordInserted(8);
        reg.recordDuplicate(1);
        Map<String, Object> snap = reg.snapshot();
        assertEquals(0.1, (Double) snap.get("failureRate"), 1e-9);
        assertEquals(1L, snap.get("dlqCount"));
        assertEquals(8L, snap.get("insertedTotal"));
        assertEquals(1L, snap.get("duplicateSkipped"));
        assertEquals(1L, snap.get("failedTotal"));
        assertEquals(10L, snap.get("consumedTotal"));
        assertEquals(10L, reg.consumedTotal());
    }

    @Test
    void backpressureBatchSizeAndConsumeRate() {
        PipelineMetricsRegistry reg = new PipelineMetricsRegistry();
        reg.setBatchSize(50);
        reg.setBackpressure(true);
        reg.setLag(2500);
        reg.recordConsumed(200);
        Map<String, Object> snap = reg.snapshot();
        assertEquals(50, snap.get("batchSize"));
        assertEquals(true, snap.get("backpressure"));
        assertEquals(2500L, snap.get("lag"));
        assertEquals(20.0, (Double) snap.get("consumeRate"), 1e-9);
        reg.setBatchSize(200);
        reg.setBackpressure(false);
        assertEquals(200, reg.batchSize());
        assertFalse(reg.backpressure());
    }
}