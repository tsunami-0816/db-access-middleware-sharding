package com.dbam.service;

import org.springframework.stereotype.Service;

/**
 * RBAC 权限矩阵（D-23，04 §3）：
 *  - read ：仅 SELECT
 *  - write：SELECT / INSERT / 带 WHERE 的 UPDATE/DELETE（WHERE 由 SqlGuard 先拦）
 *  - admin：全部 SQL 类型 + 管理接口
 * 接口维度：required ∈ {anon, read, write, admin}，等级 read(1) < write(2) < admin(3)。
 */
@Service
public class RbacService {

    /** SQL 类型放行判定：sqlType ∈ SELECT / INSERT / UPDATE / DELETE / DDL / OTHER。 */
    public boolean allowed(String role, String sqlType) {
        if (role == null || sqlType == null) {
            return false;
        }
        switch (role) {
            case "admin":
                return true;
            case "write":
                return "SELECT".equals(sqlType) || "INSERT".equals(sqlType) || "UPDATE".equals(sqlType) || "DELETE".equals(sqlType);
            case "read":
                return "SELECT".equals(sqlType);
            default:
                return false;
        }
    }

    /** 接口维度放行判定：required=anon 任何人（含匿名）；否则 role 等级需 ≥ required。 */
    public boolean allowedEndpoint(String role, String required) {
        if (required == null || "anon".equals(required)) {
            return true;
        }
        int need = level(required);
        int have = level(role);
        return have >= need && have > 0;
    }

    public int level(String role) {
        if (role == null) {
            return 0;
        }
        return switch (role) {
            case "read" -> 1;
            case "write" -> 2;
            case "admin" -> 3;
            default -> 0;
        };
    }
}