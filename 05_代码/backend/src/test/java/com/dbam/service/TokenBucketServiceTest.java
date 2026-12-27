package com.dbam.service;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** TokenBucketServiceTest（3 条 · D-25）：纯内存 Bucket 与 Redis Lua 同口径（capacity / refill / 上限封顶）。 */
class TokenBucketServiceTest {

    @Test
    void capacityExhaustedThenDenied() {
        TokenBucketService.Bucket b = new TokenBucketService.Bucket(20, 0.0, 0L);
        for (int i = 0; i < 20; i++) {
            assertTrue(b.tryAcquire(0L), "第 " + (i + 1) + " 次应放行");
        }
        assertFalse(b.tryAcquire(0L));
        assertEquals(0.0, b.tokens(), 1e-9);
    }

    @Test
    void refillByElapsedTime() {
        TokenBucketService.Bucket b = new TokenBucketService.Bucket(1, 10.0, 0L);
        assertTrue(b.tryAcquire(0L));
        assertFalse(b.tryAcquire(50L));
        assertTrue(b.tryAcquire(150L));
    }

    @Test
    void refillCappedAtCapacity() {
        TokenBucketService.Bucket b = new TokenBucketService.Bucket(5, 10.0, 0L);
        for (int i = 0; i < 5; i++) {
            assertTrue(b.tryAcquire(0L));
        }
        assertFalse(b.tryAcquire(0L));
        // 1 秒应回填 10 个但被封顶在 5 个
        for (int i = 0; i < 5; i++) {
            assertTrue(b.tryAcquire(1000L));
        }
        assertFalse(b.tryAcquire(1000L));
    }
}