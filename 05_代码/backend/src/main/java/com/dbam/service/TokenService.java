package com.dbam.service;

import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Base64;
import java.util.HexFormat;
import java.util.Set;

/**
 * HMAC-SHA256 自签 token（D-23 / D-24）：
 * 格式 v1.base64url(operator|role|expEpochSec).hex(hmacSha256(payload, DBAM_TOKEN_SECRET))。
 * 无状态；密钥只从环境变量 DBAM_TOKEN_SECRET（dbam.token.secret）读。
 */
@Service
public class TokenService {
    private static final Set<String> ROLES = Set.of("read", "write", "admin");

    private final String secret;
    private final long defaultTtlSec;

    public TokenService(@Value("${dbam.token.secret}") String secret,
                        @Value("${dbam.token.default-ttl-sec:3600}") long defaultTtlSec) {
        this.secret = secret;
        this.defaultTtlSec = defaultTtlSec;
    }

    public record TokenInfo(String operator, String role, long exp) {
    }

    public String issue(String operator, String role, Long ttlSec) {
        if (operator == null || operator.isBlank() || operator.length() > 64) {
            throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "operator 必填且长度 ≤ 64");
        }
        if (role == null || !ROLES.contains(role)) {
            throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "role 必须为 read / write / admin");
        }
        long ttl = (ttlSec == null || ttlSec <= 0) ? defaultTtlSec : Math.min(ttlSec, 86400L);
        long exp = Instant.now().getEpochSecond() + ttl;
        String payload = operator + "|" + role + "|" + exp;
        String p64 = Base64.getUrlEncoder().withoutPadding().encodeToString(payload.getBytes(StandardCharsets.UTF_8));
        return "v1." + p64 + "." + sign(p64);
    }

    public TokenInfo verify(String token) {
        if (token == null || token.isBlank()) {
            throw new BizException(ErrorCode.AUTH_401_TOKEN_MISSING);
        }
        String[] parts = token.trim().split("\\.");
        if (parts.length != 3 || !"v1".equals(parts[0])) {
            throw new BizException(ErrorCode.AUTH_401_TOKEN_INVALID);
        }
        String expect = sign(parts[1]);
        if (!constantTimeEquals(expect, parts[2])) {
            throw new BizException(ErrorCode.AUTH_401_TOKEN_INVALID);
        }
        String payload;
        try {
            payload = new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8);
        } catch (IllegalArgumentException ex) {
            throw new BizException(ErrorCode.AUTH_401_TOKEN_INVALID);
        }
        String[] f = payload.split("\\|");
        if (f.length != 3 || !ROLES.contains(f[1])) {
            throw new BizException(ErrorCode.AUTH_401_TOKEN_INVALID);
        }
        long exp;
        try {
            exp = Long.parseLong(f[2]);
        } catch (NumberFormatException ex) {
            throw new BizException(ErrorCode.AUTH_401_TOKEN_INVALID);
        }
        if (Instant.now().getEpochSecond() > exp) {
            throw new BizException(ErrorCode.AUTH_401_TOKEN_EXPIRED);
        }
        return new TokenInfo(f[0], f[1], exp);
    }

    private String sign(String p64) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return HexFormat.of().formatHex(mac.doFinal(p64.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception ex) {
            throw new IllegalStateException("HMAC 初始化失败", ex);
        }
    }

    private static boolean constantTimeEquals(String a, String b) {
        if (a == null || b == null || a.length() != b.length()) {
            return false;
        }
        int r = 0;
        for (int i = 0; i < a.length(); i++) {
            r |= a.charAt(i) ^ b.charAt(i);
        }
        return r == 0;
    }
}