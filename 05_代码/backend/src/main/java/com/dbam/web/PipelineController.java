package com.dbam.web;

import com.dbam.app.DlqReplayService;
import com.dbam.common.ApiResponse;
import com.dbam.pipeline.PipelineMetricsRegistry;
import com.dbam.web.annotation.RequireRole;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * 接口 10/11：GET /api/pipeline/metrics（D-46 / C20）· POST /api/pipeline/dlq/replay（D-45 / C19），admin。
 */
@RestController
@RequireRole("admin")
public class PipelineController {
    private final PipelineMetricsRegistry metrics;
    private final DlqReplayService replayService;

    public PipelineController(PipelineMetricsRegistry metrics, DlqReplayService replayService) {
        this.metrics = metrics;
        this.replayService = replayService;
    }

    @GetMapping("/api/pipeline/metrics")
    public ApiResponse<Map<String, Object>> metrics() {
        return ApiResponse.ok(metrics.snapshot());
    }

    @PostMapping("/api/pipeline/dlq/replay")
    public ApiResponse<Map<String, Object>> replay(@RequestBody(required = false) Map<String, Object> body) {
        int max = 0;
        if (body != null && body.get("max") instanceof Number n) {
            max = n.intValue();
        } else if (body != null && body.get("max") != null) {
            try {
                max = Integer.parseInt(String.valueOf(body.get("max")).trim());
            } catch (NumberFormatException ignored) {
                max = 0;
            }
        }
        return ApiResponse.ok(replayService.replay(max));
    }
}