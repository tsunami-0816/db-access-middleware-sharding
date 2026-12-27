package com.dbam.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 从库延迟注入 / 读超时注入开关（D-12）：Redis 键 dbam:inject:delay_ms:read / dbam:inject:read_timeout_ms，
 * 值 = 正整数毫秒，TTL 默认 300s；值 0 或不存在 = 不注入。Redis 不可用 → 读不到 → 不注入（04 §4）。
 */
@Service
public class InjectConfigService {
    private static final Logger log = LoggerFactory.getLogger(InjectConfigService.class);

    private final StringRedisTemplate redis;
    private final String delayKey;
    private final String timeoutKey;
    private final long defaultTtlSec;

    public InjectConfigService(StringRedisTemplate redis,
                              @Value("${dbam.inject.delay-key:dbam:inject:delay_ms:read}") String delayKey,
                              @Value("${dbam.inject.timeout-key:dbam:inject:read_timeout_ms}") String timeoutKey,
                              @Value("${dbam.inject.default-ttl-sec:300}") long defaultTtlSec) {
        this.redis = redis;
        this.delayKey = delayKey;
        this.timeoutKey = timeoutKey;
        this.defaultTtlSec = defaultTtlSec;
    }

    public long getReadDelayMs() {
        return readLong(delayKey);
    }

    public long getReadTimeoutMs() {
        return readLong(timeoutKey);
    }

    private long readLong(String key) {
        try {
            String v = redis.opsForValue().get(key);
            if (v == null || v.isBlank()) {
                return 0L;
            }
            long n = Long.parseLong(v.trim());
            return Math.max(0L, n);
        } catch (Exception ex) {
            log.warn("[INJECT] 读取 {} 失败，按不注入处理: {}", key, ex.toString());
            return 0L;
        }
    }

    /** 设置注入开关：0 表示取消（删键）；ttlSec 为空取默认 300。返回当前生效值与到期时间戳。 */
    public Map<String, Object> set(Long readDelayMs, Long readTimeoutMs, Long ttlSec) {
        long ttl = (ttlSec == null || ttlSec <= 0) ? defaultTtlSec : ttlSec;
        long untilSec = Instant.now().getEpochSecond() + ttl;
        try {
            if (readDelayMs != null) {
                if (readDelayMs <= 0) {
                    redis.delete(delayKey);
                } else {
                    redis.opsForValue().set(delayKey, String.valueOf(readDelayMs), Duration.ofSeconds(ttl));
                }
            }
            if (readTimeoutMs != null) {
                if (readTimeoutMs <= 0) {
                    redis.delete(timeoutKey);
                } else {
                    redis.opsForValue().set(timeoutKey, String.valueOf(readTimeoutMs), Duration.ofSeconds(ttl));
                }
            }
        } catch (Exception ex) {
            log.warn("[INJECT] 写入注入开关失败（Redis 不可用）: {}", ex.toString());
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("readDelayMs", getReadDelayMs());
        out.put("readTimeoutMs", getReadTimeoutMs());
        out.put("ttlUntil", untilSec);
        return out;
    }
}