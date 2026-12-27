package com.dbam.web;

import com.dbam.common.ApiResponse;
import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import com.dbam.service.InjectConfigService;
import com.dbam.web.annotation.RequireRole;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * 接口 8：POST /api/admin/inject/delay（D-12 / C06，admin）——
 * 入参 {readDelayMs?, readTimeoutMs?, ttlSec?}（0 = 取消）；出参 {readDelayMs, readTimeoutMs, ttlUntil}。
 */
@RestController
public class AdminController {
    private final InjectConfigService inject;

    public AdminController(InjectConfigService inject) {
        this.inject = inject;
    }

    @PostMapping("/api/admin/inject/delay")
    @RequireRole("admin")
    public ApiResponse<Map<String, Object>> injectDelay(@RequestBody Map<String, Object> body) {
        if (body == null) {
            throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "请求体不能为空");
        }
        Long delay = longField(body, "readDelayMs");
        Long timeout = longField(body, "readTimeoutMs");
        Long ttl = longField(body, "ttlSec");
        if (delay == null && timeout == null) {
            throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "readDelayMs 与 readTimeoutMs 至少给一个");
        }
        return ApiResponse.ok(inject.set(delay, timeout, ttl));
    }

    private static Long longField(Map<String, Object> body, String key) {
        Object v = body.get(key);
        if (v == null) {
            return null;
        }
        if (v instanceof Number n) {
            return n.longValue();
        }
        try {
            return Long.parseLong(String.valueOf(v).trim());
        } catch (NumberFormatException ex) {
            throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, key + " 必须为整数毫秒");
        }
    }
}