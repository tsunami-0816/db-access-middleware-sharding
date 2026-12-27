package com.dbam.service;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** RbacServiceTest（9 条 · D-23）：角色 × SQL 类型矩阵 + 接口等级矩阵。 */
class RbacServiceTest {
    private final RbacService rbac = new RbacService();

    @Test
    void readAllowsOnlySelect() {
        assertTrue(rbac.allowed("read", "SELECT"));
        assertFalse(rbac.allowed("read", "INSERT"));
        assertFalse(rbac.allowed("read", "UPDATE"));
        assertFalse(rbac.allowed("read", "DELETE"));
        assertFalse(rbac.allowed("read", "DDL"));
    }

    @Test
    void writeAllowsDml() {
        assertTrue(rbac.allowed("write", "SELECT"));
        assertTrue(rbac.allowed("write", "INSERT"));
        assertTrue(rbac.allowed("write", "UPDATE"));
        assertTrue(rbac.allowed("write", "DELETE"));
    }

    @Test
    void writeDeniesDdl() {
        assertFalse(rbac.allowed("write", "DDL"));
    }

    @Test
    void adminAllowsEverything() {
        assertTrue(rbac.allowed("admin", "SELECT"));
        assertTrue(rbac.allowed("admin", "DDL"));
        assertTrue(rbac.allowed("admin", "OTHER"));
    }

    @Test
    void unknownRoleDenied() {
        assertFalse(rbac.allowed("guest", "SELECT"));
        assertFalse(rbac.allowed(null, "SELECT"));
        assertEquals(0, rbac.level("guest"));
    }

    @Test
    void endpointAnonAlwaysAllowed() {
        assertTrue(rbac.allowedEndpoint(null, "anon"));
        assertTrue(rbac.allowedEndpoint("read", "anon"));
    }

    @Test
    void endpointReadRequiresReadOrAbove() {
        assertTrue(rbac.allowedEndpoint("read", "read"));
        assertTrue(rbac.allowedEndpoint("write", "read"));
        assertTrue(rbac.allowedEndpoint("admin", "read"));
        assertFalse(rbac.allowedEndpoint(null, "read"));
    }

    @Test
    void endpointAdminOnlyAdmin() {
        assertFalse(rbac.allowedEndpoint("read", "admin"));
        assertFalse(rbac.allowedEndpoint("write", "admin"));
        assertTrue(rbac.allowedEndpoint("admin", "admin"));
    }

    @Test
    void endpointWriteRequiresWriteOrAdmin() {
        assertFalse(rbac.allowedEndpoint("read", "write"));
        assertTrue(rbac.allowedEndpoint("write", "write"));
        assertTrue(rbac.allowedEndpoint("admin", "write"));
    }
}