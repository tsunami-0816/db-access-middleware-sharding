package com.dbam.app;

import com.dbam.pipeline.PipelineMetricsRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/**
 * 死信重放（D-45 / T-20）：POST /api/pipeline/dlq/replay ——
 * 取 t_dlq 中 status=PENDING 的行（单批上限 500）→ 用 KafkaTemplate 重发回 order_events → 成功改 REPLAYED + replayed_at。
 */
@Service
public class DlqReplayService {
    private static final Logger log = LoggerFactory.getLogger(DlqReplayService.class);

    private final NamedParameterJdbcTemplate auditJdbc;
    private final KafkaTemplate<String, String> kafkaTemplate;
    private final PipelineMetricsRegistry metrics;
    private final String topic;

    public DlqReplayService(@Qualifier("auditJdbc") NamedParameterJdbcTemplate auditJdbc,
                            @Qualifier("pipelineKafkaTemplate") KafkaTemplate<String, String> kafkaTemplate,
                            PipelineMetricsRegistry metrics,
                            @Value("${dbam.pipeline.topic:order_events}") String topic) {
        this.auditJdbc = auditJdbc;
        this.kafkaTemplate = kafkaTemplate;
        this.metrics = metrics;
        this.topic = topic;
    }

    public Map<String, Object> replay(int max) {
        int limit = (max <= 0) ? 500 : Math.min(max, 500);
        MapSqlParameterSource p = new MapSqlParameterSource();
        p.addValue("limit", limit);
        List<Map<String, Object>> rows = auditJdbc.queryForList(
                "SELECT id, event_id, payload FROM t_dlq WHERE status = 'PENDING' ORDER BY id LIMIT :limit", p);
        int replayed = 0;
        int failed = 0;
        for (Map<String, Object> row : rows) {
            long id = ((Number) row.get("id")).longValue();
            String payload = (String) row.get("payload");
            String key = row.get("event_id") == null ? "" : String.valueOf(row.get("event_id"));
            try {
                kafkaTemplate.send(topic, key, payload).get(5, TimeUnit.SECONDS);
                MapSqlParameterSource up = new MapSqlParameterSource();
                up.addValue("id", id);
                auditJdbc.update("UPDATE t_dlq SET status = 'REPLAYED', replayed_at = NOW(3) WHERE id = :id", up);
                replayed++;
            } catch (Exception ex) {
                failed++;
                log.error("[DLQ-REPLAY] 重放 id={} 失败: {}", id, ex.toString());
            }
        }
        Long remaining = auditJdbc.queryForObject("SELECT COUNT(*) FROM t_dlq WHERE status = 'PENDING'", new MapSqlParameterSource(), Long.class);
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("replayed", replayed);
        out.put("failed", failed);
        out.put("remainingPending", remaining == null ? 0L : remaining);
        return out;
    }
}