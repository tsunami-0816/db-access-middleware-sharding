package com.dbam.common;

/** 错误码枚举（D-31 · 架构 §5.2 全表）。code 同时写入 t_sql_audit.error_code，审计与响应可对齐。 */
public enum ErrorCode {
    OK("0", 200, "OK"),
    AUTH_401_TOKEN_MISSING("AUTH_401_TOKEN_MISSING", 401, "未带 Authorization"),
    AUTH_401_TOKEN_INVALID("AUTH_401_TOKEN_INVALID", 401, "token 签名不对或格式非法"),
    AUTH_401_TOKEN_EXPIRED("AUTH_401_TOKEN_EXPIRED", 401, "token 已过期"),
    AUTH_403_ROLE_DENIED("AUTH_403_ROLE_DENIED", 403, "RBAC 越权"),
    RATE_429("RATE_429", 429, "触发限流，令牌桶无令牌"),
    SQL_400_BAD_REQUEST("SQL_400_BAD_REQUEST", 400, "入参缺失或类型错误"),
    SQL_400_PARSE_ERROR("SQL_400_PARSE_ERROR", 400, "SQL 解析失败"),
    SQL_400_MULTI_STATEMENT("SQL_400_MULTI_STATEMENT", 400, "不允许多语句"),
    SQL_400_TIMEOUT("SQL_400_TIMEOUT", 400, "SQL 执行超时"),
    SQL_400_DIALECT_UNSUPPORTED("SQL_400_DIALECT_UNSUPPORTED", 400, "方言无法安全转换，需人工改写"),
    SQL_403_DDL("SQL_403_DDL", 403, "白名单拒绝：DDL"),
    SQL_403_DELETE_NO_WHERE("SQL_403_DELETE_NO_WHERE", 403, "白名单拒绝：无 WHERE 的 DELETE"),
    SQL_403_UPDATE_NO_WHERE("SQL_403_UPDATE_NO_WHERE", 403, "白名单拒绝：无 WHERE 的 UPDATE"),
    SQL_403_ROW_LIMIT("SQL_403_ROW_LIMIT", 403, "白名单拒绝：无 LIMIT 的 SELECT * 或 maxRows 超上限"),
    SQL_403_TABLE_NOT_ALLOWED("SQL_403_TABLE_NOT_ALLOWED", 403, "白名单拒绝：非白名单表"),
    SQL_500_EXEC("SQL_500_EXEC", 500, "数据库执行异常"),
    SYS_500("SYS_500", 500, "未归类系统错");

    private final String code;
    private final int httpStatus;
    private final String message;

    ErrorCode(String code, int httpStatus, String message) {
        this.code = code;
        this.httpStatus = httpStatus;
        this.message = message;
    }

    public String code() {
        return code;
    }

    public int httpStatus() {
        return httpStatus;
    }

    public String message() {
        return message;
    }
}