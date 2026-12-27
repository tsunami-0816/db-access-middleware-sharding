package com.dbam.service;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * DialectAdapterTest（20 条 · C14/C15）：5 条规则正例各 3 条 = 15 条（含 2 条边界）+ 拒绝 4 条 + 原样透传 1 条。
 * 逐条断言 translated == 期望 SQL（白盒规则层，不连真实 Oracle）。
 */
class DialectAdapterTest {
    private final DialectAdapter adapter = new DialectAdapter();

    private String translateOk(String sql) {
        DialectAdapter.Result r = adapter.translate(sql);
        assertFalse(r.unsupported, "不应被拒绝: " + r.reasons);
        return r.translated;
    }

    // ---------- R1 ROWNUM → LIMIT（3 条） ----------
    @Test
    void rownumLeToLimit() {
        assertEquals("SELECT * FROM t_order WHERE user_id = 1 LIMIT 10",
                translateOk("SELECT * FROM t_order WHERE user_id = 1 AND ROWNUM <= 10"));
    }

    @Test
    void rownumLtIsBoundaryNMinus1() {
        DialectAdapter.Result r = adapter.translate("SELECT * FROM t_order WHERE user_id = 1 AND ROWNUM < 5");
        assertFalse(r.unsupported);
        assertEquals("SELECT * FROM t_order WHERE user_id = 1 LIMIT 4", r.translated);
        assertTrue(r.appliedRules.contains("ROWNUM_TO_LIMIT"));
    }

    @Test
    void rownumWhereOnlyClause() {
        assertEquals("SELECT id FROM t_order LIMIT 20",
                translateOk("SELECT id FROM t_order WHERE ROWNUM <= 20"));
    }

    // ---------- R2 NVL → IFNULL（3 条） ----------
    @Test
    void nvlSimple() {
        DialectAdapter.Result r = adapter.translate("SELECT NVL(amount, 0) FROM t_order WHERE user_id = 1");
        assertFalse(r.unsupported);
        assertEquals("SELECT IFNULL(amount, 0) FROM t_order WHERE user_id = 1", r.translated);
        assertEquals(java.util.List.of("NVL_TO_IFNULL"), r.appliedRules);
    }

    @Test
    void nvlNestedIsBoundary() {
        assertEquals("SELECT IFNULL(IFNULL(amount, 0), 1) FROM t_order",
                translateOk("SELECT NVL(NVL(amount, 0), 1) FROM t_order"));
    }

    @Test
    void nvlInWhere() {
        assertEquals("SELECT id FROM t_order WHERE user_id = 1 AND IFNULL(status, 'CREATED') = 'PAID'",
                translateOk("SELECT id FROM t_order WHERE user_id = 1 AND NVL(status, 'CREATED') = 'PAID'"));
    }

    // ---------- R3 DATE 精度归一（3 条） ----------
    @Test
    void toDateLiteral() {
        DialectAdapter.Result r = adapter.translate(
                "SELECT * FROM t_order WHERE created_at >= TO_DATE('2026-12-20', 'yyyy-mm-dd')");
        assertFalse(r.unsupported);
        assertEquals("SELECT * FROM t_order WHERE created_at >= DATE '2026-12-20'", r.translated);
        assertEquals(java.util.List.of("DATE_PRECISION"), r.appliedRules);
    }

    @Test
    void truncSysdate() {
        DialectAdapter.Result r = adapter.translate("SELECT * FROM t_order WHERE created_at >= TRUNC(SYSDATE)");
        assertFalse(r.unsupported);
        assertEquals("SELECT * FROM t_order WHERE created_at >= DATE(NOW())", r.translated);
        assertTrue(r.appliedRules.contains("DATE_PRECISION"));
    }

    @Test
    void systimestampToNow6() {
        assertEquals("SELECT NOW(6) AS ts FROM t_order",
                translateOk("SELECT SYSTIMESTAMP AS ts FROM t_order"));
    }

    // ---------- R4 CONCAT || （3 条） ----------
    @Test
    void pipeLiteralWithColumn() {
        DialectAdapter.Result r = adapter.translate("SELECT 'order-' || order_no FROM t_order WHERE user_id = 1");
        assertFalse(r.unsupported);
        assertEquals("SELECT CONCAT('order-', order_no) FROM t_order WHERE user_id = 1", r.translated);
        assertEquals(java.util.List.of("CONCAT_PIPE"), r.appliedRules);
    }

    @Test
    void pipeTwoColumns() {
        assertEquals("SELECT CONCAT(a.order_no, b.sku) FROM t_order a JOIN t_order_item b ON a.id = b.order_idx LIMIT 5",
                translateOk("SELECT a.order_no || b.sku FROM t_order a JOIN t_order_item b ON a.id = b.order_idx LIMIT 5"));
    }

    @Test
    void pipeInsideStringLiteralUntouched() {
        DialectAdapter.Result r = adapter.translate("SELECT 'a||b' AS s FROM t_order");
        assertFalse(r.unsupported);
        assertEquals("SELECT 'a||b' AS s FROM t_order", r.translated);
        assertTrue(r.appliedRules.isEmpty());
    }

    // ---------- R5 SYSDATE → NOW()（2 条） ----------
    @Test
    void sysdateToNow() {
        DialectAdapter.Result r = adapter.translate("SELECT id FROM t_order WHERE created_at < SYSDATE");
        assertFalse(r.unsupported);
        assertEquals("SELECT id FROM t_order WHERE created_at < NOW()", r.translated);
        assertEquals(java.util.List.of("SYSDATE_TO_NOW"), r.appliedRules);
    }

    @Test
    void sysdateInLiteralUntouched() {
        DialectAdapter.Result r = adapter.translate("SELECT 'SYSDATE' AS s FROM t_order");
        assertFalse(r.unsupported);
        assertEquals("SELECT 'SYSDATE' AS s FROM t_order", r.translated);
    }

    // ---------- 组合 / HINT / 空白（3 条） ----------
    @Test
    void combinedRownumThenNvl() {
        DialectAdapter.Result r = adapter.translate(
                "SELECT NVL(amount, 0) FROM t_order WHERE user_id = 1 AND ROWNUM <= 5");
        assertFalse(r.unsupported);
        assertEquals("SELECT IFNULL(amount, 0) FROM t_order WHERE user_id = 1 LIMIT 5", r.translated);
        assertEquals(java.util.List.of("ROWNUM_TO_LIMIT", "NVL_TO_IFNULL"), r.appliedRules);
    }

    @Test
    void hintCommentPreserved() {
        DialectAdapter.Result r = adapter.translate(
                "/* HINT: master */ SELECT NVL(amount, 0) FROM t_order WHERE user_id = 1");
        assertFalse(r.unsupported);
        assertEquals("/* HINT: master */ SELECT IFNULL(amount, 0) FROM t_order WHERE user_id = 1", r.translated);
    }

    @Test
    void whitespaceCollapsed() {
        assertEquals("SELECT IFNULL(amount,0) FROM t_order",
                translateOk("SELECT  NVL(amount,0)\nFROM t_order"));
    }

    // ---------- 拒绝（4 条） ----------
    @Test
    void rejectConnectBy() {
        DialectAdapter.Result r = adapter.translate(
                "SELECT * FROM t_order START WITH id = 1 CONNECT BY PRIOR id = parent_id");
        assertTrue(r.unsupported);
        assertNull(r.translated);
        assertTrue(r.reasons.contains("CONNECT_BY"));
        assertTrue(r.reasons.contains("START_WITH"));
    }

    @Test
    void rejectPivot() {
        DialectAdapter.Result r = adapter.translate(
                "SELECT * FROM t_order PIVOT (SUM(amount) FOR status IN ('PAID','DONE'))");
        assertTrue(r.unsupported);
        assertNull(r.translated);
        assertTrue(r.reasons.contains("PIVOT"));
    }

    @Test
    void rejectOuterJoinPlus() {
        DialectAdapter.Result r = adapter.translate(
                "SELECT * FROM t_order a, t_order_item b WHERE a.id = b.order_idx(+)");
        assertTrue(r.unsupported);
        assertNull(r.translated);
        assertTrue(r.reasons.contains("OUTER_JOIN_PLUS"));
    }

    @Test
    void rejectRegexpLike() {
        DialectAdapter.Result r = adapter.translate("SELECT id FROM t_order WHERE REGEXP_LIKE(order_no, '^NO')");
        assertTrue(r.unsupported);
        assertTrue(r.reasons.contains("REGEXP_LIKE"));
    }

    // ---------- 原样透传（1 条） ----------
    @Test
    void plainMysqlPassThrough() {
        DialectAdapter.Result r = adapter.translate("SELECT id, order_no FROM t_order WHERE user_id = 1");
        assertFalse(r.unsupported);
        assertEquals("SELECT id, order_no FROM t_order WHERE user_id = 1", r.translated);
        assertTrue(r.appliedRules.isEmpty());
        assertTrue(r.reasons.isEmpty());
    }

    // ---------- 5.5 评审 P2-2 返修回归（D-32 / D-34 / D-35 三处边界） ----------
    @Test
    void rownumBindVariableToLimit() {
        DialectAdapter.Result r = adapter.translate("SELECT id FROM t_order WHERE ROWNUM <= ?");
        assertFalse(r.unsupported, "不应被拒绝: " + r.reasons);
        assertEquals("SELECT id FROM t_order LIMIT ?", r.translated);
        assertTrue(r.appliedRules.contains("ROWNUM_TO_LIMIT"));
    }

    @Test
    void rownumBindLtRejected() {
        DialectAdapter.Result r = adapter.translate("SELECT id FROM t_order WHERE ROWNUM < ?");
        assertTrue(r.unsupported);
        assertNull(r.translated);
        assertTrue(r.reasons.contains("ROWNUM_BIND_LT"));
    }

    @Test
    void rownumEqualsRejected() {
        DialectAdapter.Result r = adapter.translate("SELECT id FROM t_order WHERE ROWNUM = 1");
        assertTrue(r.unsupported);
        assertTrue(r.reasons.contains("ROWNUM_UNSUPPORTED_FORM"));
    }

    @Test
    void rownumNestedSubqueryOnlyOuterRewritten() {
        DialectAdapter.Result r = adapter.translate(
                "SELECT * FROM (SELECT id FROM t_order WHERE ROWNUM <= 10) x WHERE ROWNUM <= 5");
        assertFalse(r.unsupported, "不应被拒绝: " + r.reasons);
        assertEquals("SELECT * FROM (SELECT id FROM t_order WHERE ROWNUM <= 10) x LIMIT 5", r.translated);
        assertTrue(r.appliedRules.contains("ROWNUM_TO_LIMIT"));
    }

    @Test
    void toDateThreeArgsRejected() {
        DialectAdapter.Result r = adapter.translate(
                "SELECT * FROM t_order WHERE created_at >= TO_DATE('2026-01-01', 'yyyy-mm-dd', 'x')");
        assertTrue(r.unsupported);
        assertNull(r.translated);
        assertTrue(r.reasons.contains("TO_DATE_ARGS"));
    }

    @Test
    void toDateFormatNotYmdRejected() {
        DialectAdapter.Result r = adapter.translate(
                "SELECT * FROM t_order WHERE created_at >= TO_DATE('2026-01-01', 'yyyy/mm/dd')");
        assertTrue(r.unsupported);
        assertNull(r.translated);
        assertTrue(r.reasons.contains("TO_DATE_FORMAT"));
    }

    @Test
    void pipeThreeSegmentsNestedConcat() {
        DialectAdapter.Result r = adapter.translate("SELECT a || b || c FROM t_order");
        assertFalse(r.unsupported, "不应被拒绝: " + r.reasons);
        assertEquals("SELECT CONCAT(CONCAT(a, b), c) FROM t_order", r.translated);
        assertTrue(r.appliedRules.contains("CONCAT_PIPE"));
    }

    @Test
    void pipeUnicodeOperatorSupported() {
        DialectAdapter.Result r = adapter.translate("SELECT a \u2016 b FROM t_order");
        assertFalse(r.unsupported, "不应被拒绝: " + r.reasons);
        assertEquals("SELECT CONCAT(a, b) FROM t_order", r.translated);
        assertTrue(r.appliedRules.contains("CONCAT_PIPE"));
    }

    @Test
    void unicodePipeInsideLiteralUntouched() {
        DialectAdapter.Result r = adapter.translate("SELECT 'a\u2016b' AS s FROM t_order");
        assertFalse(r.unsupported);
        assertEquals("SELECT 'a\u2016b' AS s FROM t_order", r.translated);
        assertTrue(r.appliedRules.isEmpty());
    }
}