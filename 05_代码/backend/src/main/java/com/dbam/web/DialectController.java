package com.dbam.web;

import com.dbam.common.ApiResponse;
import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import com.dbam.service.DialectAdapter;
import com.dbam.web.annotation.RequireRole;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 接口 7：POST /api/dialect/translate（D-35 / C14–C15，read+，不执行只改写）：
 * 可转换 → code=0 + {original, translated, appliedRules[], unsupported:false}；
 * 不可安全转换 → code=SQL_400_DIALECT_UNSUPPORTED + data{original, translated:null, unsupported:true, reasons[]}。
 */
@RestController
public class DialectController {
    private final DialectAdapter adapter;

    public DialectController(DialectAdapter adapter) {
        this.adapter = adapter;
    }

    @PostMapping("/api/dialect/translate")
    @RequireRole("read")
    public ApiResponse<Map<String, Object>> translate(@RequestBody Map<String, Object> body) {
        String sql = body == null || body.get("sql") == null ? null : String.valueOf(body.get("sql"));
        if (sql == null || sql.isBlank()) {
            throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "sql 不能为空");
        }
        DialectAdapter.Result r = adapter.translate(sql);
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("original", r.original);
        data.put("translated", r.translated);
        data.put("appliedRules", r.appliedRules);
        data.put("unsupported", r.unsupported);
        data.put("reasons", r.reasons);
        if (r.unsupported) {
            return new ApiResponse<>(ErrorCode.SQL_400_DIALECT_UNSUPPORTED.code(),
                    "方言无法安全转换，需人工改写", data, com.dbam.common.TraceContext.get());
        }
        return ApiResponse.ok(data);
    }
}