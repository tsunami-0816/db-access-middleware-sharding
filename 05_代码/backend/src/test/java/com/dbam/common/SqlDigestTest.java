package com.dbam.common;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** SqlDigestTest（2 条 · D-26 脱敏）：字面量 → ?，超长截断到 512。 */
class SqlDigestTest {

    @Test
    void masksStringAndNumericLiterals() {
        assertEquals("SELECT * FROM t_order WHERE user_id = ? AND status = ? AND amount > ?",
                SqlDigest.digest("SELECT * FROM t_order WHERE user_id = 123 AND status = 'PAID' AND amount > 99.5"));
    }

    @Test
    void truncatesTo512AndFoldsWhitespace() {
        String longSql = "SELECT   id\nFROM   t_order WHERE order_no IN (" + "1,".repeat(600) + "1)";
        String d = SqlDigest.digest(longSql);
        assertEquals(512, d.length());
        assertTrue(d.startsWith("SELECT id FROM t_order WHERE order_no IN ("));
    }
}