package com.dbam.web;

import com.dbam.common.ApiResponse;
import com.dbam.service.AuditService;
import com.dbam.web.annotation.RequireRole;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/** 接口 6：GET /api/audit/logs（D-27 / C11，admin，按 operator / status / from / to 分页）。 */
@RestController
public class AuditController {
    private final AuditService auditService;

    public AuditController(AuditService auditService) {
        this.auditService = auditService;
    }

    @GetMapping("/api/audit/logs")
    @RequireRole("admin")
    public ApiResponse<Map<String, Object>> logs(@RequestParam(required = false) String operator,
                                                 @RequestParam(required = false) String status,
                                                 @RequestParam(required = false) String from,
                                                 @RequestParam(required = false) String to,
                                                 @RequestParam(defaultValue = "1") int page,
                                                 @RequestParam(defaultValue = "20") int size) {
        return ApiResponse.ok(auditService.query(operator, status, from, to, page, size));
    }
}