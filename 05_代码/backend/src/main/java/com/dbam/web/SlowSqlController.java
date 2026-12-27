package com.dbam.web;

import com.dbam.common.ApiResponse;
import com.dbam.service.SlowSqlRecorder;
import com.dbam.web.annotation.RequireRole;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/** 接口 12：GET /api/slow-sql?minMs=100&page=&size=（D-49 / C21，admin 分页）。 */
@RestController
public class SlowSqlController {
    private final SlowSqlRecorder slowSql;

    public SlowSqlController(SlowSqlRecorder slowSql) {
        this.slowSql = slowSql;
    }

    @GetMapping("/api/slow-sql")
    @RequireRole("admin")
    public ApiResponse<Map<String, Object>> list(@RequestParam(defaultValue = "100") long minMs,
                                                 @RequestParam(defaultValue = "1") int page,
                                                 @RequestParam(defaultValue = "20") int size) {
        return ApiResponse.ok(slowSql.query(minMs, page, size));
    }
}