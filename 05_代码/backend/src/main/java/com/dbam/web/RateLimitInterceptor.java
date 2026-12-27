package com.dbam.web;

import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import com.dbam.common.TraceContext;
import com.dbam.service.AuditService;
import com.dbam.service.TokenBucketService;
import com.dbam.service.TokenService;
import com.dbam.web.annotation.RateLimited;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerInterceptor;

/**
 * L3 步 3：Redis Lua 令牌桶（key rl:{operator}，capacity=20，refill=10/s）——无令牌 → 429 RATE_429，
 * 并写审计 status=RATE_LIMITED、rate_limited=1（不执行 SQL）。Redis 不可用 → 令牌桶服务内降级放行（WARN）。
 */
@Component
public class RateLimitInterceptor implements HandlerInterceptor {
    private final TokenBucketService bucket;
    private final AuditService auditService;

    public RateLimitInterceptor(TokenBucketService bucket, AuditService auditService) {
        this.bucket = bucket;
        this.auditService = auditService;
    }

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        if (!(handler instanceof HandlerMethod hm) || !hm.hasMethodAnnotation(RateLimited.class)) {
            return true;
        }
        Object attr = request.getAttribute(AuthInterceptor.ATTR_TOKEN);
        if (!(attr instanceof TokenService.TokenInfo info)) {
            return true;
        }
        if (bucket.tryAcquire(info.operator())) {
            return true;
        }
        AuditService.AuditRecord r = new AuditService.AuditRecord();
        r.traceId = TraceContext.getOrNew();
        r.operator = info.operator();
        r.role = info.role();
        r.sqlType = "OTHER";
        r.sqlDigest = "(rate-limited)";
        r.status = "RATE_LIMITED";
        r.rateLimited = true;
        r.errorCode = ErrorCode.RATE_429.code();
        auditService.record(r);
        throw new BizException(ErrorCode.RATE_429, "触发限流：令牌桶无令牌（capacity=" + bucket.capacity() + "）");
    }
}