package com.dbam.common;

/** 统一响应外壳 {code,message,data,traceId}（D-20）。traceId 由 TraceIdFilter 写入 TraceContext。 */
public class ApiResponse<T> {
    private String code;
    private String message;
    private T data;
    private String traceId;

    public ApiResponse() {
    }

    public ApiResponse(String code, String message, T data, String traceId) {
        this.code = code;
        this.message = message;
        this.data = data;
        this.traceId = traceId;
    }

    public static <T> ApiResponse<T> ok(T data) {
        return new ApiResponse<>(ErrorCode.OK.code(), ErrorCode.OK.message(), data, TraceContext.get());
    }

    public static <T> ApiResponse<T> fail(ErrorCode ec, String message, T data) {
        return new ApiResponse<>(ec.code(), message == null ? ec.message() : message, data, TraceContext.get());
    }

    public String getCode() {
        return code;
    }

    public void setCode(String code) {
        this.code = code;
    }

    public String getMessage() {
        return message;
    }

    public void setMessage(String message) {
        this.message = message;
    }

    public T getData() {
        return data;
    }

    public void setData(T data) {
        this.data = data;
    }

    public String getTraceId() {
        return traceId;
    }

    public void setTraceId(String traceId) {
        this.traceId = traceId;
    }
}