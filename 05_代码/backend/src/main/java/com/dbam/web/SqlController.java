package com.dbam.web;

import com.dbam.app.SqlExecuteAppService;
import com.dbam.app.SqlExecuteRequest;
import com.dbam.common.ApiResponse;
import com.dbam.service.TokenService;
import com.dbam.web.annotation.RateLimited;
import com.dbam.web.annotation.RequireRole;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * 接口 2：POST /api/sql/execute（D-18 / C08–C12、C15）——
 * read/write/admin 可调（read 仅 SELECT 由 RbacService 判）；经 @RateLimited 令牌桶限流。
 */
@RestController
public class SqlController {
    private final SqlExecuteAppService service;

    public SqlController(SqlExecuteAppService service) {
        this.service = service;
    }

    @PostMapping("/api/sql/execute")
    @RequireRole("read")
    @RateLimited
    public ApiResponse<Map<String, Object>> execute(@RequestBody SqlExecuteRequest req, HttpServletRequest request) {
        TokenService.TokenInfo info = (TokenService.TokenInfo) request.getAttribute(AuthInterceptor.ATTR_TOKEN);
        return ApiResponse.ok(service.execute(info, req));
    }
}