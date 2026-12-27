package com.dbam.service;

import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** SqlGuardServiceTest（7 条 · D-21/D-22）：白名单 5 闸 + 多语句 + 合法 SQL 放行。 */
class SqlGuardServiceTest {
    private final SqlGuardService guard = new SqlGuardService();

    private ErrorCode codeOf(String sql) {
        return assertThrows(BizException.class, () -> guard.guard(sql)).getErrorCode();
    }

    @Test
    void selectStarWithoutLimitRejected() {
        assertEquals(ErrorCode.SQL_403_ROW_LIMIT, codeOf("SELECT * FROM t_order WHERE user_id = 1"));
    }

    @Test
    void selectStarWithLimitAllowed() {
        SqlGuardService.SqlInfo info = guard.guard("SELECT * FROM t_order WHERE user_id = 1 LIMIT 10");
        assertEquals("SELECT", info.sqlType);
        assertTrue(info.hasStar);
        assertTrue(info.hasLimit);
        assertTrue(info.tables.contains("t_order"));
    }

    @Test
    void deleteWithoutWhereRejected() {
        assertEquals(ErrorCode.SQL_403_DELETE_NO_WHERE, codeOf("DELETE FROM t_order"));
    }

    @Test
    void updateWithoutWhereRejected() {
        assertEquals(ErrorCode.SQL_403_UPDATE_NO_WHERE, codeOf("UPDATE t_order SET status = 'DONE'"));
    }

    @Test
    void ddlRejected() {
        assertEquals(ErrorCode.SQL_403_DDL, codeOf("DROP TABLE t_order"));
        assertEquals(ErrorCode.SQL_403_DDL, codeOf("CREATE TABLE t_x (id BIGINT)"));
    }

    // ---------- 5.5 评审 P1-1 返修回归：注释前缀的 DDL 伪装必须仍被 SQL_403_DDL 拒 ----------
    @Test
    void ddlWithBlockCommentPrefixRejected() {
        assertEquals(ErrorCode.SQL_403_DDL, codeOf("/* c */ DROP TABLE t_order"));
        assertEquals(ErrorCode.SQL_403_DDL, codeOf("/* c */ /* d */ TRUNCATE TABLE t_order"));
    }

    @Test
    void ddlWithLineCommentPrefixRejected() {
        assertEquals(ErrorCode.SQL_403_DDL, codeOf("-- c\nDROP TABLE t_order"));
        assertEquals(ErrorCode.SQL_403_DDL, codeOf("# c\nCREATE TABLE t_x (id BIGINT)"));
        assertEquals(ErrorCode.SQL_403_DDL, codeOf("-- a\n-- b\nALTER TABLE t_order ADD COLUMN c INT"));
    }

    @Test
    void nonDmlStatementRejectedAsDdl() {
        assertEquals(ErrorCode.SQL_403_DDL, codeOf("SET @a = 1"));
        assertEquals(ErrorCode.SQL_403_DDL, codeOf("GRANT ALL ON *.* TO 'x'@'%'"));
    }

    @Test
    void commentPrefixOnLegalDmlStillAllowed() {
        SqlGuardService.SqlInfo info = guard.guard("/* c */ SELECT id FROM t_order WHERE user_id = 1 LIMIT 5");
        assertEquals("SELECT", info.sqlType);
        assertEquals(ErrorCode.SQL_403_DELETE_NO_WHERE, codeOf("/* c */ DELETE FROM t_order"));
    }

    @Test
    void nonWhitelistTableRejected() {
        assertEquals(ErrorCode.SQL_403_TABLE_NOT_ALLOWED, codeOf("SELECT id FROM mysql.user LIMIT 1"));
        assertEquals(ErrorCode.SQL_403_TABLE_NOT_ALLOWED, codeOf("SELECT id FROM t_sql_audit WHERE id = 1"));
    }

    @Test
    void multiStatementRejected() {
        assertEquals(ErrorCode.SQL_400_MULTI_STATEMENT,
                codeOf("SELECT id FROM t_order WHERE user_id = 1 LIMIT 1; DROP TABLE t_order"));
    }

    @Test
    void whereUpdateAndSelectColumnsAllowed() {
        SqlGuardService.SqlInfo u = guard.guard("UPDATE t_order SET status = 'PAID' WHERE id = 1");
        assertEquals("UPDATE", u.sqlType);
        assertTrue(u.hasWhere);
        SqlGuardService.SqlInfo s = guard.guard("SELECT id, order_no FROM t_order WHERE user_id = ?");
        assertEquals("SELECT", s.sqlType);
        assertFalse(s.hasStar);
        assertFalse(s.hasLimit);
    }
}