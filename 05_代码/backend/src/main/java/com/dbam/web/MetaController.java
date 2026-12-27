package com.dbam.web;

import com.dbam.common.ApiResponse;
import com.dbam.service.MetaService;
import com.dbam.web.annotation.RequireRole;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/** 接口 3/4/5：/api/meta/tables · /api/meta/shards · /api/meta/routes（read+，D-28 / D-08 / C13）。 */
@RestController
@RequestMapping("/api/meta")
@RequireRole("read")
public class MetaController {
    private final MetaService metaService;

    public MetaController(MetaService metaService) {
        this.metaService = metaService;
    }

    @GetMapping("/tables")
    public ApiResponse<Map<String, Object>> tables() {
        return ApiResponse.ok(metaService.tables());
    }

    @GetMapping("/shards")
    public ApiResponse<Map<String, Object>> shards() {
        return ApiResponse.ok(metaService.shards());
    }

    @GetMapping("/routes")
    public ApiResponse<Map<String, Object>> routes() {
        return ApiResponse.ok(metaService.routes());
    }
}