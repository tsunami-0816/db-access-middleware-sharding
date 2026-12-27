package com.dbam.service;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** ShadowVerifierTest（2 条 · D-15/C07）：行数 + CRC32 合计都相等才算影子库一致。 */
class ShadowVerifierTest {

    @Test
    void equalWhenRowsAndChecksumMatch() {
        assertTrue(ShadowVerifier.isEqual(2000, 123456789L, 2000, 123456789L));
        assertTrue(ShadowVerifier.isEqual(0, 0L, 0, 0L));
    }

    @Test
    void notEqualWhenRowsOrChecksumDiffer() {
        assertFalse(ShadowVerifier.isEqual(2000, 123456789L, 1999, 123456789L));
        assertFalse(ShadowVerifier.isEqual(2000, 123456789L, 2000, 123456780L));
    }
}