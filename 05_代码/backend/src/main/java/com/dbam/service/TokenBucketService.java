package com.dbam.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Service;

import java.util.List;

/**
 * Redis Lua 令牌桶限流（D-25）：key rl:{operator} Hash{tokens, ts}，capacity=20、refill=10/s，TTL 120s。
 * Lua 原子：按 (now-ts)/1000*refill 回填到 ≤capacity → 有令牌则 -1 返回 1，否则 0。
 * Redis 不可用 → 降级放行（返回 true）并打 WARN（网络失败分支，04 §4）。
 */
@Service
public class TokenBucketService {
    private static final Logger log = LoggerFactory.getLogger(TokenBucketService.class);

    private static final String LUA = """
            local key = KEYS[1]
            local capacity = tonumber(ARGV[1])
            local refill = tonumber(ARGV[2])
            local now = tonumber(ARGV[3])
            local ttl = tonumber(ARGV[4])
            local cost = tonumber(ARGV[5])
            local data = redis.call('HMGET', key, 'tokens', 'ts')
            local tokens = tonumber(data[1])
            local ts = tonumber(data[2])
            if tokens == nil then
              tokens = capacity
              ts = now
            end
            local delta = now - ts
            if delta < 0 then delta = 0 end
            tokens = math.min(capacity, tokens + delta / 1000.0 * refill)
            local allowed = 0
            if tokens >= cost then
              tokens = tokens - cost
              allowed = 1
            end
            redis.call('HSET', key, 'tokens', tostring(tokens), 'ts', tostring(now))
            redis.call('EXPIRE', key, ttl)
            return allowed
            """;

    private final StringRedisTemplate redis;
    private final int capacity;
    private final int refillPerSec;
    private final long keyTtlSec;
    private final boolean enabled;
    private final DefaultRedisScript<Long> script;

    public TokenBucketService(StringRedisTemplate redis,
                              @Value("${dbam.rate-limit.capacity:20}") int capacity,
                              @Value("${dbam.rate-limit.refill-per-sec:10}") int refillPerSec,
                              @Value("${dbam.rate-limit.key-ttl-sec:120}") long keyTtlSec,
                              @Value("${dbam.rate-limit.enabled:true}") boolean enabled) {
        this.redis = redis;
        this.capacity = capacity;
        this.refillPerSec = refillPerSec;
        this.keyTtlSec = keyTtlSec;
        this.enabled = enabled;
        this.script = new DefaultRedisScript<>(LUA, Long.class);
    }

    public boolean enabled() {
        return enabled;
    }

    public int capacity() {
        return capacity;
    }

    /** 尝试取 1 个令牌；Redis 异常 → 降级放行。 */
    public boolean tryAcquire(String operator) {
        if (!enabled) {
            return true;
        }
        try {
            Long r = redis.execute(script, List.of("rl:" + operator),
                    String.valueOf(capacity), String.valueOf(refillPerSec),
                    String.valueOf(System.currentTimeMillis()), String.valueOf(keyTtlSec), "1");
            return r == null || r == 1L;
        } catch (Exception ex) {
            log.warn("[RATE] Redis 不可用，令牌桶降级放行 operator={} : {}", operator, ex.toString());
            return true;
        }
    }

    /** 纯逻辑内存版令牌桶（与 Lua 同口径，用于单测，不依赖 Redis）。 */
    public static final class Bucket {
        private double tokens;
        private long ts;
        private final int capacity;
        private final double refillPerSec;

        public Bucket(int capacity, double refillPerSec, long nowMs) {
            this.capacity = capacity;
            this.refillPerSec = refillPerSec;
            this.tokens = capacity;
            this.ts = nowMs;
        }

        public boolean tryAcquire(long nowMs) {
            long delta = Math.max(0, nowMs - ts);
            tokens = Math.min(capacity, tokens + delta / 1000.0 * refillPerSec);
            if (tokens >= 1.0) {
                tokens -= 1.0;
                ts = nowMs;
                return true;
            }
            ts = nowMs;
            return false;
        }

        public double tokens() {
            return tokens;
        }
    }
}