package com.dbam.web;

import com.dbam.common.ApiResponse;
import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import com.dbam.service.TokenService;
import com.dbam.web.annotation.PublicEndpoint;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 接口 1：POST /api/auth/token（D-29 / C10）—— 演示用本机签发接口：
 * 仅 127.0.0.1 / ::1 可调；secret 必须等于环境变量 DBAM_TOKEN_SECRET（dbam.token.secret），否则 401。
 */
@RestController
public class AuthController {
    private final TokenService tokenService;
    private final String secret;

    public AuthController(TokenService tokenService, @Value("${dbam.token.secret}") String secret) {
        this.tokenService = tokenService;
        this.secret = secret;
    }

    @PostMapping("/api/auth/token")
    @PublicEndpoint
    public ApiResponse<Map<String, Object>> issue(@RequestBody Map<String, Object> body, HttpServletRequest request) {
        String ip = request.getRemoteAddr();
        boolean local = "127.0.0.1".equals(ip) || "0:0:0:0:0:0:0:1".equals(ip) || "::1".equals(ip);
        if (!local) {
            throw new BizException(ErrorCode.AUTH_403_ROLE_DENIED, "仅本机 127.0.0.1 可调用签发接口");
        }
        if (body == null) {
            throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "请求体不能为空");
        }
        String operator = body.get("operator") == null ? null : String.valueOf(body.get("operator"));
        String role = body.get("role") == null ? null : String.valueOf(body.get("role"));
        String sec = body.get("secret") == null ? null : String.valueOf(body.get("secret"));
        if (sec == null || !constantTimeEquals(sec, secret)) {
            throw new BizException(ErrorCode.AUTH_401_TOKEN_INVALID, "secret 不正确");
        }
        Long ttlSec = null;
        Object t = body.get("ttlSec");
        if (t instanceof Number n) {
            ttlSec = n.longValue();
        } else if (t instanceof String s && !s.isBlank()) {
            try {
                ttlSec = Long.parseLong(s.trim());
            } catch (NumberFormatException ex) {
                throw new BizException(ErrorCode.SQL_400_BAD_REQUEST, "ttlSec 必须为整数");
            }
        }
        String token = tokenService.issue(operator, role, ttlSec);
        TokenService.TokenInfo info = tokenService.verify(token);
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("token", token);
        data.put("operator", info.operator());
        data.put("role", info.role());
        data.put("expiresAt", info.exp());
        return ApiResponse.ok(data);
    }

    private static boolean constantTimeEquals(String a, String b) {
        if (a == null || b == null) {
            return false;
        }
        return MessageDigest.isEqual(a.getBytes(StandardCharsets.UTF_8), b.getBytes(StandardCharsets.UTF_8));
    }
}