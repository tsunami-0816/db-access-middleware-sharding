package com.dbam.web;

import com.dbam.common.BizException;
import com.dbam.common.ErrorCode;
import com.dbam.service.RbacService;
import com.dbam.service.TokenService;
import com.dbam.web.annotation.PublicEndpoint;
import com.dbam.web.annotation.RequireRole;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerInterceptor;

/**
 * L3 步 2：Authorization: Bearer &lt;token&gt; 验签 + 过期 → operator / role；未标注 @PublicEndpoint 且未标注
 * @RequireRole 的接口按 admin 处理（默认拒绝）；角色不足 → AUTH_403_ROLE_DENIED（D-23）。
 */
@Component
public class AuthInterceptor implements HandlerInterceptor {
    public static final String ATTR_TOKEN = "dbam.token";

    private final TokenService tokenService;
    private final RbacService rbac;

    public AuthInterceptor(TokenService tokenService, RbacService rbac) {
        this.tokenService = tokenService;
        this.rbac = rbac;
    }

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        if (!(handler instanceof HandlerMethod hm)) {
            return true;
        }
        if (hm.hasMethodAnnotation(PublicEndpoint.class) || hm.getBeanType().isAnnotationPresent(PublicEndpoint.class)) {
            return true;
        }
        RequireRole rr = hm.getMethodAnnotation(RequireRole.class);
        if (rr == null) {
            rr = hm.getBeanType().getAnnotation(RequireRole.class);
        }
        String required = rr == null ? "admin" : rr.value();
        if ("anon".equals(required)) {
            return true;
        }
        String auth = request.getHeader("Authorization");
        if (auth == null || auth.isBlank()) {
            throw new BizException(ErrorCode.AUTH_401_TOKEN_MISSING);
        }
        String token = auth.trim();
        if (token.regionMatches(true, 0, "Bearer ", 0, 7)) {
            token = token.substring(7).trim();
        }
        TokenService.TokenInfo info = tokenService.verify(token);
        if (!rbac.allowedEndpoint(info.role(), required)) {
            throw new BizException(ErrorCode.AUTH_403_ROLE_DENIED,
                    "角色 " + info.role() + " 无权访问（需要 " + required + " 及以上）");
        }
        request.setAttribute(ATTR_TOKEN, info);
        return true;
    }
}