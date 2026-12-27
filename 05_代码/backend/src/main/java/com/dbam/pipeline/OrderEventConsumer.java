package com.dbam.pipeline;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.Acknowledgment;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;

/**
 * 订单事件批量消费（D-41 · D-44 / L5）：
 * @KafkaListener BATCH + MANUAL_IMMEDIATE —— 正常事件交给 BatchAggregator（≥200 或 1s 兜底 flush 后 ack）；
 * 坏事件（解析失败 / 字段缺失）本地重试 3 次（200/400/800ms 退避）→ 发 DLT order_events.DLT + 写 db_audit.t_dlq(PENDING)。
 */
@Component
public class OrderEventConsumer {
    private static final Logger log = LoggerFactory.getLogger(OrderEventConsumer.class);

    private final ObjectMapper mapper = new ObjectMapper();
    private final BatchAggregator aggregator;
    private final PipelineMetricsRegistry metrics;
    private final NamedParameterJdbcTemplate auditJdbc;
    private final KafkaTemplate<String, String> kafkaTemplate;
    private final String dltTopic;

    public OrderEventConsumer(BatchAggregator aggregator, PipelineMetricsRegistry metrics,
                              @Qualifier("auditJdbc") NamedParameterJdbcTemplate auditJdbc,
                              @Qualifier("pipelineKafkaTemplate") KafkaTemplate<String, String> kafkaTemplate,
                              @Value("${dbam.pipeline.dlt-topic:order_events.DLT}") String dltTopic) {
        this.aggregator = aggregator;
        this.metrics = metrics;
        this.auditJdbc = auditJdbc;
        this.kafkaTemplate = kafkaTemplate;
        this.dltTopic = dltTopic;
    }

    @KafkaListener(topics = "${dbam.pipeline.topic:order_events}", groupId = "dbam-pipeline",
            containerFactory = "batchFactory", autoStartup = "${dbam.pipeline.consumer-auto-startup:true}")
    public void onBatch(List<ConsumerRecord<String, String>> records, Acknowledgment ack) {
        List<OrderEvent> good = new ArrayList<>();
        for (ConsumerRecord<String, String> rec : records) {
            OrderEvent e = parseWithRetry(rec);
            if (e != null && e.valid()) {
                good.add(e);
            } else {
                handleBad(rec, e == null ? "parse/invalid event" : "missing required field");
            }
        }
        metrics.recordConsumed(records.size());
        aggregator.add(good, ack);
    }

    private OrderEvent parseWithRetry(ConsumerRecord<String, String> rec) {
        for (int attempt = 0; attempt < 3; attempt++) {
            try {
                return mapper.readValue(rec.value(), OrderEvent.class);
            } catch (Exception ex) {
                sleep(200L << attempt);
            }
        }
        return null;
    }

    private void handleBad(ConsumerRecord<String, String> rec, String reason) {
        try {
            kafkaTemplate.send(dltTopic, rec.key(), rec.value());
        } catch (Exception ex) {
            log.error("[DLT] 发送 {} 失败（t_dlq 仍记 PENDING）: {}", dltTopic, ex.toString());
        }
        try {
            MapSqlParameterSource p = new MapSqlParameterSource();
            p.addValue("topic", dltTopic);
            p.addValue("partitionNo", rec.partition());
            p.addValue("offsetNo", rec.offset());
            p.addValue("eventId", extractEventId(rec.value()));
            p.addValue("payload", rec.value());
            p.addValue("errorMsg", reason);
            p.addValue("retryCount", 3);
            auditJdbc.update("INSERT INTO t_dlq(topic, partition_no, offset_no, event_id, payload, error_msg, retry_count, status) "
                    + "VALUES (:topic, :partitionNo, :offsetNo, :eventId, :payload, :errorMsg, :retryCount, 'PENDING')", p);
        } catch (Exception ex) {
            log.error("[DLT] 写 t_dlq 失败: {}", ex.toString());
        }
        metrics.recordFailed(1);
        metrics.recordDlq();
        log.info("[DLT] bad event -> {} partition={} offset={} reason={}", dltTopic, rec.partition(), rec.offset(), reason);
    }

    private String extractEventId(String payload) {
        try {
            OrderEvent e = mapper.readValue(payload, OrderEvent.class);
            if (e != null && e.eventId != null && e.eventId.length() <= 64) {
                return e.eventId;
            }
        } catch (Exception ignored) {
            // 坏 payload 无 eventId
        }
        return null;
    }

    private static void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
        }
    }
}