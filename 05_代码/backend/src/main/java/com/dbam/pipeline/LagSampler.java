package com.dbam.pipeline;

import org.apache.kafka.clients.admin.AdminClient;
import org.apache.kafka.clients.admin.ListOffsetsResult;
import org.apache.kafka.clients.admin.OffsetSpec;
import org.apache.kafka.clients.admin.TopicDescription;
import org.apache.kafka.common.TopicPartition;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/**
 * 背压采样（D-43 / T-19）：每 2s 采一次 lag = Σ(endOffset - committedOffset)（AdminClient）；
 * lag > 2000 → 批大小 200→50，日志 [BACKPRESSURE] lag=… batch=50；lag < 300 → 恢复 200。
 * Kafka 不可达时静默跳过（不影响主接口）。
 */
@Component
public class LagSampler {
    private static final Logger log = LoggerFactory.getLogger(LagSampler.class);

    private final KafkaAdmin kafkaAdmin;
    private final PipelineMetricsRegistry metrics;
    private final String topic;
    private final String group;
    private final long bpLag;
    private final long recoverLag;
    private final int bpBatch;
    private final int normalBatch;

    public LagSampler(KafkaAdmin kafkaAdmin, PipelineMetricsRegistry metrics,
                      @Value("${dbam.pipeline.topic:order_events}") String topic,
                      @Value("${dbam.pipeline.group:dbam-pipeline}") String group,
                      @Value("${dbam.pipeline.backpressure-lag:2000}") long bpLag,
                      @Value("${dbam.pipeline.backpressure-recover-lag:300}") long recoverLag,
                      @Value("${dbam.pipeline.backpressure-batch-size:50}") int bpBatch,
                      @Value("${dbam.pipeline.batch-size:200}") int normalBatch) {
        this.kafkaAdmin = kafkaAdmin;
        this.metrics = metrics;
        this.topic = topic;
        this.group = group;
        this.bpLag = bpLag;
        this.recoverLag = recoverLag;
        this.bpBatch = bpBatch;
        this.normalBatch = normalBatch;
    }

    @Scheduled(fixedDelay = 2000, initialDelay = 5000)
    public void sample() {
        try (AdminClient client = AdminClient.create(kafkaAdmin.getConfigurationProperties())) {
            TopicDescription td = client.describeTopics(List.of(topic)).allTopicNames().get(3, TimeUnit.SECONDS).get(topic);
            List<TopicPartition> tps = new ArrayList<>();
            Map<TopicPartition, OffsetSpec> req = new HashMap<>();
            for (org.apache.kafka.common.TopicPartitionInfo p : td.partitions()) {
                TopicPartition tp = new TopicPartition(topic, p.partition());
                tps.add(tp);
                req.put(tp, OffsetSpec.latest());
            }
            Map<TopicPartition, ListOffsetsResult.ListOffsetsResultInfo> end = client.listOffsets(req).all().get(3, TimeUnit.SECONDS);
            Map<TopicPartition, org.apache.kafka.clients.consumer.OffsetAndMetadata> committed =
                    client.listConsumerGroupOffsets(group).partitionsToOffsetAndMetadata().get(3, TimeUnit.SECONDS);
            long lag = 0L;
            for (TopicPartition tp : tps) {
                long e = end.containsKey(tp) ? end.get(tp).offset() : 0L;
                long c = (committed != null && committed.containsKey(tp) && committed.get(tp) != null) ? committed.get(tp).offset() : 0L;
                lag += Math.max(0L, e - c);
            }
            metrics.setLag(lag);
            if (lag > bpLag && metrics.batchSize() != bpBatch) {
                metrics.setBatchSize(bpBatch);
                metrics.setBackpressure(true);
                log.info("[BACKPRESSURE] lag={} batch={}", lag, bpBatch);
            } else if (lag < recoverLag && metrics.backpressure()) {
                metrics.setBatchSize(normalBatch);
                metrics.setBackpressure(false);
                log.info("[BACKPRESSURE-RECOVER] lag={} batch={}", lag, normalBatch);
            }
        } catch (Exception ex) {
            log.debug("[LAG] 采样跳过（Kafka 不可达或尚未建 topic）: {}", ex.toString());
        }
    }
}