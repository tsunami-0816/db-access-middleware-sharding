package com.dbam.service;

import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import net.sf.jsqlparser.parser.CCJSqlParserUtil;
import net.sf.jsqlparser.statement.Statement;
import net.sf.jsqlparser.statement.Statements;
import net.sf.jsqlparser.statement.delete.Delete;
import net.sf.jsqlparser.statement.insert.Insert;
import net.sf.jsqlparser.statement.select.Select;
import net.sf.jsqlparser.statement.update.Update;
import net.sf.jsqlparser.util.TablesNamesFinder;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * SqlGuardService（D-21 解析 + D-22 白名单 5 闸）。
 * 5 闸顺序（写死，04 §L3）：① 非白名单表 → SQL_403_TABLE_NOT_ALLOWED；② DDL → SQL_403_DDL；
 * ③ DELETE 无 WHERE → SQL_403_DELETE_NO_WHERE；④ UPDATE 无 WHERE → SQL_403_UPDATE_NO_WHERE；
 * ⑤ SELECT * 无 LIMIT（或 maxRows 超上限）→ SQL_403_ROW_LIMIT。
 */
@Service
public class SqlGuardService {
    /** 白名单逻辑表（ShardingSphere 逻辑表名） */
    public static final Set<String> ALLOWED_TABLES = Set.of("t_order", "t_order_item");

    private static final Pattern SELECT_STAR = Pattern.compile("(?is)\\bselect\\s+(distinct\\s+)?([a-z_][\\w`]*\\.)?\\*\\s+from\\b");
    private static final Pattern LIMIT = Pattern.compile("(?i)\\blimit\\s+\\d+");
    private static final Pattern DDL_WORDS = Pattern.compile("(?i)^\\s*(create|alter|drop|truncate|rename|grant|revoke|comment|call|set|lock|unlock)\\b");
    /** 仅这 4 类语句允许通过白名单闸门（5.5 评审 P1-1：其余一律 SQL_403_DDL）。 */
    private static final Set<String> DML_TYPES = Set.of("SELECT", "INSERT", "UPDATE", "DELETE");

    /** 剥掉 SQL 最前面连续的空白与注释（块注释、双减号行注释、井号行注释），返回第一段可读语句头（评审 P1-1）。 */
    static String stripLeadingComments(String sql) {
        if (sql == null) {
            return "";
        }
        int i = 0;
        int n = sql.length();
        while (i < n) {
            char c = sql.charAt(i);
            if (Character.isWhitespace(c) || c == '\uFEFF') {
                i++;
            } else if (c == '/' && i + 1 < n && sql.charAt(i + 1) == '*') {
                int end = sql.indexOf("*/", i + 2);
                if (end < 0) {
                    return "";
                }
                i = end + 2;
            } else if ((c == '-' && i + 1 < n && sql.charAt(i + 1) == '-') || c == '#') {
                int nl = sql.indexOf('\n', i);
                if (nl < 0) {
                    return "";
                }
                i = nl + 1;
            } else {
                break;
            }
        }
        return sql.substring(i);
    }

    public static final class SqlInfo {
        public String sqlType;      // SELECT / INSERT / UPDATE / DELETE / DDL / OTHER
        public List<String> tables = new ArrayList<>();
        public boolean hasWhere;
        public boolean hasLimit;
        public boolean hasStar;
    }

    /** 解析 + 闸门；违规直接抛 BizException(对应 ErrorCode)。 */
    public SqlInfo guard(String sql) {
        SqlInfo info = analyze(sql);
        check(info);
        return info;
    }

    /** 仅解析不判闸（供路由推导 / 审计摘要使用）。 */
    public SqlInfo analyze(String sql) {
        if (sql == null || sql.isBlank()) {
            throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "sql 不能为空");
        }
        String trimmed = sql.trim();
        while (trimmed.endsWith(";")) {
            trimmed = trimmed.substring(0, trimmed.length() - 1).trim();
        }
        if (trimmed.contains(";")) {
            throw new BizException(ErrorCode.SQL_400_MULTI_STATEMENT);
        }
        Statement stmt;
        try {
            Statements statements = CCJSqlParserUtil.parseStatements(trimmed);
            List<Statement> list = statements.getStatements();
            if (list == null || list.isEmpty()) {
                throw new BizException(ErrorCode.SQL_400_PARSE_ERROR);
            }
            if (list.size() > 1) {
                throw new BizException(ErrorCode.SQL_400_MULTI_STATEMENT);
            }
            stmt = list.get(0);
        } catch (BizException be) {
            throw be;
        } catch (Exception ex) {
            // 5.5 评审 P1-1：解析失败时也不能只看 ^ 锚定的头部——块注释 / 双减号 / 换行前缀会绕过，先剥前缀注释再判
            if (DDL_WORDS.matcher(stripLeadingComments(trimmed)).find()) {
                SqlInfo ddlInfo = new SqlInfo();
                ddlInfo.sqlType = "DDL";
                return ddlInfo;
            }
            throw new BizException(ErrorCode.SQL_400_PARSE_ERROR, "SQL 解析失败: " + ex.getMessage());
        }
        SqlInfo info = new SqlInfo();
        if (stmt instanceof Select) {
            info.sqlType = "SELECT";
        } else if (stmt instanceof Insert) {
            info.sqlType = "INSERT";
        } else if (stmt instanceof Update u) {
            info.sqlType = "UPDATE";
            info.hasWhere = u.getWhere() != null;
        } else if (stmt instanceof Delete d) {
            info.sqlType = "DELETE";
            info.hasWhere = d.getWhere() != null;
        } else {
            // 5.5 评审 P1-1：任何非 SELECT/INSERT/UPDATE/DELETE 的语句（DROP/CREATE/ALTER/TRUNCATE/GRANT/SET/SHOW 等）
            // 一律按 DDL 拒绝，不再依赖 ^ 锚定的正则（注释前缀、换行前缀均可绕过旧写法）
            info.sqlType = "DDL";
        }
        if (!"DDL".equals(info.sqlType)) {
            try {
                info.tables = new ArrayList<>(new LinkedHashSet<>(new TablesNamesFinder().getTableList(stmt)));
            } catch (Exception ex) {
                throw new BizException(ErrorCode.SQL_400_PARSE_ERROR, "表名解析失败: " + ex.getMessage());
            }
        }
        info.hasLimit = LIMIT.matcher(trimmed).find();
        info.hasStar = SELECT_STAR.matcher(trimmed).find();
        return info;
    }

    /** 白名单 5 闸（顺序固定）。 */
    public void check(SqlInfo info) {
        // ① 表白名单（DDL 语句先走 ②，须先判 DDL 再判表——DDL 报 SQL_403_DDL 更准确）
        if ("DDL".equals(info.sqlType) || !DML_TYPES.contains(info.sqlType)) {
            throw new BizException(ErrorCode.SQL_403_DDL);
        }
        for (String t : info.tables) {
            String name = t.replace("`", "").toLowerCase(Locale.ROOT);
            if (name.contains(".")) {
                name = name.substring(name.indexOf('.') + 1);
            }
            if (!ALLOWED_TABLES.contains(name)) {
                throw new BizException(ErrorCode.SQL_403_TABLE_NOT_ALLOWED, "表不在白名单: " + t);
            }
        }
        // ③ DELETE 无 WHERE
        if ("DELETE".equals(info.sqlType) && !info.hasWhere) {
            throw new BizException(ErrorCode.SQL_403_DELETE_NO_WHERE);
        }
        // ④ UPDATE 无 WHERE
        if ("UPDATE".equals(info.sqlType) && !info.hasWhere) {
            throw new BizException(ErrorCode.SQL_403_UPDATE_NO_WHERE);
        }
        // ⑤ SELECT * 无 LIMIT
        if ("SELECT".equals(info.sqlType) && info.hasStar && !info.hasLimit) {
            throw new BizException(ErrorCode.SQL_403_ROW_LIMIT, "SELECT * 必须带 LIMIT");
        }
    }

    /** 判断 SELECT 是否含聚合函数（供路由说明 / 元数据用）。 */
    public static boolean hasAggregate(String sql) {
        String up = sql.toUpperCase(Locale.ROOT);
        for (String fn : new String[]{"COUNT(", "SUM(", "AVG(", "MIN(", "MAX("}) {
            if (up.contains(fn)) {
                return true;
            }
        }
        return false;
    }

    /** 取 SQL 中第一个 ? 占位之前出现的子串长度等辅助（供测试用）。 */
    static int countPlaceholdersBefore(String sql, int pos) {
        int c = 0;
        for (int i = 0; i < pos && i < sql.length(); i++) {
            if (sql.charAt(i) == '?') {
                c++;
            }
        }
        return c;
    }

    static boolean matches(Pattern p, String s) {
        Matcher m = p.matcher(s);
        return m.find();
    }
}