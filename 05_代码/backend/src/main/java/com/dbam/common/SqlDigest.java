package com.dbam.common;

import java.util.regex.Pattern;

/**
 * SQL 脱敏摘要（D-26）：字面量（字符串 / 数字）→ ?，空白折叠，截断 512。
 * 用于 t_sql_audit.sql_digest / t_slow_sql.sql_digest，避免把敏感字面量原样落表。
 */
public final class SqlDigest {
    private static final Pattern LITERAL = Pattern.compile("'(?:[^']|'')*'|\\b-?\\d+(?:\\.\\d+)?\\b");
    private static final int MAX_LEN = 512;

    private SqlDigest() {
    }

    public static String digest(String sql) {
        if (sql == null) {
            return "";
        }
        String s = LITERAL.matcher(sql.trim()).replaceAll("?");
        s = s.replaceAll("\\s+", " ").trim();
        return s.length() > MAX_LEN ? s.substring(0, MAX_LEN) : s;
    }
}