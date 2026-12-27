package com.dbam.web;

import com.dbam.common.ApiResponse;
import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import com.dbam.common.TraceContext;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;

import java.util.LinkedHashMap;
import java.util.Map;

/** 统一异常出口：BizException → 对应错误码与 HTTP 状态；入参错 → SQL_400_BAD_REQUEST；其他 → SYS_500（D-20 / D-31）。 */
@RestControllerAdvice
public class GlobalExceptionHandler {
    private static final Logger log = LoggerFactory.getLogger(GlobalExceptionHandler.class);

    @ExceptionHandler(BizException.class)
    public ResponseEntity<ApiResponse<Object>> handleBiz(BizException ex) {
        ErrorCode ec = ex.getErrorCode();
        Object data = null;
        if (ec == ErrorCode.RATE_429) {
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("traceId", TraceContext.get());
            d.put("rateLimited", true);
            d.put("elapsedMs", 0);
            data = d;
        }
        return ResponseEntity.status(ec.httpStatus()).body(ApiResponse.fail(ec, ex.getMessage(), data));
    }

    @ExceptionHandler({MethodArgumentNotValidException.class, MissingServletRequestParameterException.class,
            MethodArgumentTypeMismatchException.class, HttpMessageNotReadableException.class})
    public ResponseEntity<ApiResponse<Object>> handleBadRequest(Exception ex) {
        return ResponseEntity.status(ErrorCode.SQL_400_BAD_REQUEST.httpStatus())
                .body(ApiResponse.fail(ErrorCode.SQL_400_BAD_REQUEST, "入参缺失或类型错误: " + shortMsg(ex), null));
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<ApiResponse<Object>> handleOther(Exception ex) {
        log.error("[SYS_500] 未归类系统错: {}", ex.toString(), ex);
        return ResponseEntity.status(ErrorCode.SYS_500.httpStatus())
                .body(ApiResponse.fail(ErrorCode.SYS_500, "未归类系统错: " + ex.getClass().getSimpleName(), null));
    }

    private static String shortMsg(Exception ex) {
        String m = ex.getMessage();
        if (m == null) {
            return ex.getClass().getSimpleName();
        }
        return m.length() > 200 ? m.substring(0, 200) : m;
    }
}