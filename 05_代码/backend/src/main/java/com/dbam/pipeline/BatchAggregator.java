package com.dbam.pipeline;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.Acknowledgment;
import org.springframework.stereotype.Component;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * 批次聚合器（D-41 / D-44 / C18）：listener 把 poll 到的一批记录放进内存缓冲（一个 Chunk = 一批事件 + 它的 ack）；
 * flush 触发二选一：① 缓冲事件数 ≥ dbam.pipeline.batch-size（背压时降为 50）立即 flush；
 * ② 定时器每 200ms 检查「缓冲非空且最早一条入队已 ≥ flush-interval-ms(1000)」→ flush。
 * flush = 幂等批量写 t_order → 只对写成功的 Chunk 手动 ack（MANUAL_IMMEDIATE）；
 * 写库失败：该批留在缓冲、不 ack、等退避窗口后重试；累计失败超过 write-max-attempts（默认 3 次重试 = 首写 + 3 次共 4 次尝试）
 * 仍失败 → 发 DLT order_events.DLT + 写 db_audit.t_dlq(PENDING)（retry_count=失败次数）后再 ack 该批，不让丢消息也不让链路卡死。
 * 日志 [FLUSH] size=… waitedMs=… 作 C18 证据。
 * 5.5 独立评审 P1-2 返修：原实现 pendingAcks 是平铺列表、写失败不清 pendingAcks，下一批成功会把失败批 offset 一并 ack → 丢消息。
 */
@Component
public class BatchAggregator {
    private static final Logger log = LoggerFactory.getLogger(BatchAggregator.class);

    /** 一个分片批：事件列表 + 这一批的 ack（ack 必须跟批绑定，失败批绝不提前 ack）。 */
    private static final class Chunk {
        final List<OrderEvent> events;
        final Acknowledgment ack;
        int failures;
        long lastAttemptAt;

        Chunk(List<OrderEvent> events, Acknowledgment ack) {
            this.events = events;
            this.ack = ack;
        }
    }

    private final IdempotentOrderWriter writer;
    private final PipelineMetricsRegistry metrics;
    private final KafkaTemplate<String, String> kafkaTemplate;
    private final NamedParameterJdbcTemplate auditJdbc;
    private final String dltTopic;
    private final long flushIntervalMs;
    private final long checkMs;
    private final int maxRetries;
    private final ObjectMapper mapper = new ObjectMapper();

    private final Deque<Chunk> buffer = new ArrayDeque<>();
    private long firstEnqueueAt = 0L;
    private long flushCount = 0L;
    private ScheduledExecutorService scheduler;

    public BatchAggregator(IdempotentOrderWriter writer, PipelineMetricsRegistry metrics,
                           @Qualifier("pipelineKafkaTemplate") KafkaTemplate<String, String> kafkaTemplate,
                           @Qualifier("auditJdbc") NamedParameterJdbcTemplate auditJdbc,
                           @Value("${dbam.pipeline.dlt-topic:order_events.DLT}") String dltTopic,
                           @Value("${dbam.pipeline.flush-interval-ms:1000}") long flushIntervalMs,
                           @Value("${dbam.pipeline.flush-check-ms:200}") long checkMs,
                           @Value("${dbam.pipeline.write-max-retries:3}") int maxRetries) {
        this.writer = writer;
        this.metrics = metrics;
        this.kafkaTemplate = kafkaTemplate;
        this.auditJdbc = auditJdbc;
        this.dltTopic = dltTopic;
        this.flushIntervalMs = flushIntervalMs;
        this.checkMs = checkMs;
        this.maxRetries = Math.max(0, maxRetries);
    }

    @PostConstruct
    public void start() {
        scheduler = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "dbam-flush-timer");
            t.setDaemon(true);
            return t;
        });
        scheduler.scheduleWithFixedDelay(this::flushCheck, checkMs, checkMs, TimeUnit.MILLISECONDS);
    }

    /** 8.5/10.7 关服务：先把余量尽力 flush 掉再关定时器（D-41「关闭时 flush 余量」）。 */
    @PreDestroy
    public void stop() {
        if (scheduler != null) {
            scheduler.shutdown();
        }
        try {
            synchronized (this) {
                if (!buffer.isEmpty()) {
                    int n = flushNow();
                    log.info("[FLUSH] @PreDestroy 余量 flush size={} flushed={}", bufferedEvents(), n);
                }
            }
        } catch (Exception ex) {
            log.warn("[FLUSH] @PreDestroy 余量 flush 失败（不 ack，等重投）: {}", ex.toString());
        } finally {
            if (scheduler != null) {
                scheduler.shutdownNow();
            }
        }
    }

    public void add(List<OrderEvent> events, Acknowledgment ack) {
        if (events == null || events.isEmpty()) {
            if (ack != null) {
                ack.acknowledge();
            }
            return;
        }
        boolean needFlush;
        synchronized (this) {
            if (buffer.isEmpty()) {
                firstEnqueueAt = System.currentTimeMillis();
            }
            buffer.addLast(new Chunk(new ArrayList<>(events), ack));
            needFlush = bufferedEvents() >= metrics.batchSize();
        }
        if (needFlush) {
            flushNow();
        }
    }

    /** 定时器入口：最早一条入队 ≥ flush-interval-ms 即刷。 */
    void flushCheck() {
        try {
            long due;
            synchronized (this) {
                if (buffer.isEmpty()) {
                    return;
                }
                long now = System.currentTimeMillis();
                Chunk head = buffer.peekFirst();
                if (head.failures > 0 && now - head.lastAttemptAt < flushIntervalMs) {
                    return; // 失败退避窗口内不重试
                }
                due = now - firstEnqueueAt;
            }
            if (due >= flushIntervalMs) {
                flushNow();
            }
        } catch (Exception ex) {
            log.warn("[FLUSH-CHECK] 定时检查异常: {}", ex.toString());
        }
    }

    /**
     * 立即 flush；返回本次真正写出并 ack 的事件条数。
     * 5.5 评审 P1-2：只有写成功的 Chunk 才 ack；失败的 Chunk 留在缓冲里（不丢 offset），
     * 超过重试上限的 Chunk 转 DLT + t_dlq 后再 ack。
     */
    public synchronized int flushNow() {
        if (buffer.isEmpty()) {
            return 0;
        }
        long now = System.currentTimeMillis();
        Chunk head = buffer.peekFirst();
        if (head.failures > 0 && now - head.lastAttemptAt < flushIntervalMs) {
            return 0; // 退避窗口内（避免 200ms 定时器打爆重试）
        }
        long waitedMs = firstEnqueueAt == 0 ? 0 : now - firstEnqueueAt;
        List<Chunk> batch = new ArrayList<>(buffer);
        List<OrderEvent> events = new ArrayList<>();
        for (Chunk c : batch) {
            events.addAll(c.events);
        }
        IdempotentOrderWriter.WriteResult r;
        try {
            r = writer.writeAll(events);
        } catch (Exception ex) {
            onWriteFailure(batch, ex);
            return 0;
        }
        buffer.removeAll(batch);
        firstEnqueueAt = buffer.isEmpty() ? 0L : System.currentTimeMillis();
        flushCount++;
        metrics.recordInserted(r.inserted);
        metrics.recordDuplicate(r.duplicateSkipped);
        log.info("[FLUSH] seq={} size={} waitedMs={} inserted={} duplicateSkipped={}", flushCount, events.size(), waitedMs, r.inserted, r.duplicateSkipped);
        for (Chunk c : batch) {
            ackQuietly(c, "flush-ok");
        }
        return events.size();
    }

    /** 写失败：整批都不 ack（留在缓冲里等下一轮重试）；失败次数超上限的 Chunk 转 DLT + t_dlq 后再 ack。 */
    private void onWriteFailure(List<Chunk> batch, Exception ex) {
        long now = System.currentTimeMillis();
        int total = 0;
        for (Chunk c : batch) {
            c.failures++;
            c.lastAttemptAt = now;
            total += c.events.size();
            if (c.failures > maxRetries) {
                deadLetter(c, ex);
                buffer.remove(c);
                ackQuietly(c, "dead-letter");
            }
        }
        if (buffer.isEmpty()) {
            firstEnqueueAt = 0L;
        }
        metrics.recordFailed(total);
        // Q-013 诊断：原实现只打 ex.toString() 丢掉了 Caused by 栈（BadSqlGrammarException 看不到底层 MySQL/ShardingSphere 真实报错），
        // 改为把异常对象交给 logback 打完整堆栈，并把根因一句话带在消息尾部（便于 grep）。
        log.error("[FLUSH] 写库失败 size={} failures={}（不 ack、留缓冲重试；超过 {} 次重试转 DLT）: {} | rootCause={}",
                total, batch.isEmpty() ? 0 : batch.get(0).failures, maxRetries, ex.toString(), rootCause(ex), ex);
    }

    /** 取异常链最底层根因（Q-013 诊断用）："类名: message"（截断 400 字符）。 */
    static String rootCause(Throwable ex) {
        Throwable t = ex;
        int depth = 0;
        while (t != null && t.getCause() != null && t.getCause() != t && depth++ < 20) {
            t = t.getCause();
        }
        if (t == null) {
            return "-";
        }
        String s = t.getClass().getName() + ": " + t.getMessage();
        return s.length() > 400 ? s.substring(0, 400) : s;
    }

    /** 写库重试耗尽 → 每条事件发 DLT + 写 t_dlq(PENDING)，payload 存事件 JSON（可被 /api/pipeline/dlq/replay 重放）。 */
    private void deadLetter(Chunk c, Exception ex) {
        int retryCount = c.failures - 1;
        for (OrderEvent e : c.events) {
            String payload;
            try {
                payload = mapper.writeValueAsString(e);
            } catch (Exception mex) {
                payload = "{}";
            }
            String eventId = e == null ? null : e.eventId;
            try {
                kafkaTemplate.send(dltTopic, eventId == null ? "" : eventId, payload);
            } catch (Exception kex) {
                log.error("[DLT] 发送 {} 失败（t_dlq 仍记 PENDING）: {}", dltTopic, kex.toString());
            }
            try {
                MapSqlParameterSource p = new MapSqlParameterSource();
                p.addValue("topic", dltTopic);
                p.addValue("partitionNo", -1);
                p.addValue("offsetNo", -1L);
                p.addValue("eventId", eventId);
                p.addValue("payload", payload);
                String msg = "write failed after " + c.failures + " attempts: " + ex;
                p.addValue("errorMsg", msg.length() > 500 ? msg.substring(0, 500) : msg);
                p.addValue("retryCount", retryCount);
                auditJdbc.update("INSERT INTO t_dlq(topic, partition_no, offset_no, event_id, payload, error_msg, retry_count, status) "
                        + "VALUES (:topic, :partitionNo, :offsetNo, :eventId, :payload, :errorMsg, :retryCount, 'PENDING')", p);
            } catch (Exception dex) {
                log.error("[DLT] 写 t_dlq 失败: {}", dex.toString());
            }
            metrics.recordDlq();
        }
        log.info("[DLT] 写失败批 {} 条 -> {}（retryCount={}）", c.events.size(), dltTopic, retryCount);
    }

    private void ackQuietly(Chunk c, String phase) {
        if (c.ack == null) {
            return;
        }
        try {
            c.ack.acknowledge();
        } catch (Exception ex) {
            log.warn("[FLUSH] ack 失败 phase={}: {}", phase, ex.toString());
        }
    }

    private int bufferedEvents() {
        int n = 0;
        for (Chunk c : buffer) {
            n += c.events.size();
        }
        return n;
    }

    public synchronized int pendingSize() {
        return bufferedEvents();
    }

    public synchronized long flushCount() {
        return flushCount;
    }
}