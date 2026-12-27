package com.dbam.web;

import com.dbam.common.ApiResponse;
import com.dbam.service.ShadowVerifier;
import com.dbam.web.annotation.RequireRole;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/** 接口 9：GET /api/shadow/verify（D-15 / C07，admin）—— 主库 vs 影子库逐片 COUNT + CRC32 checksum + 最大延迟。 */
@RestController
public class ShadowController {
    private final ShadowVerifier verifier;

    public ShadowController(ShadowVerifier verifier) {
        this.verifier = verifier;
    }

    @GetMapping("/api/shadow/verify")
    @RequireRole("admin")
    public ApiResponse<Map<String, Object>> verify() {
        return ApiResponse.ok(verifier.verify());
    }
}