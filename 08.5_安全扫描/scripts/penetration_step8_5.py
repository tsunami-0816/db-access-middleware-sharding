#!/usr/bin/env python3
"""第 8.5 步接口级安全渗透探针（本地 127.0.0.1:8099，只读/无破坏）。

用法：
    py -3.11 penetration_step8_5.py <project_root> <out_json>
输出：逐项记录真实请求方法与路径、HTTP 状态、业务 code、是否通过预期。
不输出 token/secret；只发只读查询与鉴权探测。
"""
import concurrent.futures as cf
import json
import sys
import time
from collections import Counter
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8099"
results = []


def load_env(project_root: Path):
    env = {}
    for line in (project_root / "05_代码" / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def call(method, path, token=None, body=None, headers=None, timeout=15):
    h = dict(headers or {})
    if token:
        h["Authorization"] = "Bearer " + token
    r = requests.request(method, BASE + path, headers=h, json=body, timeout=timeout)
    try:
        payload = r.json()
    except Exception:
        payload = {"_raw": r.text[:500]}
    return r, payload


def record(cid, name, expected, method, path, r, payload, passed, note="", body_excerpt=None):
    results.append({
        "id": cid,
        "name": name,
        "expected": expected,
        "method": method,
        "path": path,
        "body_excerpt": body_excerpt,
        "http_status": r.status_code,
        "code": payload.get("code") if isinstance(payload, dict) else None,
        "message": (str(payload.get("message", ""))[:240] if isinstance(payload, dict) else ""),
        "passed": bool(passed),
        "note": note,
    })


def issue(secret, operator, role, ttl=None):
    body = {"operator": operator, "role": role, "secret": secret}
    if ttl is not None:
        body["ttlSec"] = ttl
    r, p = call("POST", "/api/auth/token", body=body)
    if r.status_code == 200 and p.get("code") == "0":
        return p["data"]["token"], p["data"]
    raise RuntimeError(f"issue token failed: {r.status_code} {p}")


def main():
    project_root = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    env = load_env(project_root)
    secret = env["DBAM_TOKEN_SECRET"]

    # 1) 签名密钥错误
    r, p = call("POST", "/api/auth/token", body={"operator": "attacker", "role": "admin", "secret": "wrong-secret"})
    record("PEN-01", "token 签发错误 secret 应 401", "401/AUTH_401_TOKEN_INVALID", "POST", "/api/auth/token", r, p,
           r.status_code == 401 and p.get("code") == "AUTH_401_TOKEN_INVALID", body_excerpt="{operator:attacker,role:admin,secret:wrong-secret}")

    # 2) 签发三种角色
    read_tok, read_meta = issue(secret, "sec_read_8_5", "read")
    write_tok, _ = issue(secret, "sec_write_8_5", "write")
    admin_tok, admin_meta = issue(secret, "sec_admin_8_5", "admin")

    # 3) 未授权访问矩阵
    unauth_cases = [
        ("GET", "/api/meta/tables", None),
        ("POST", "/api/sql/execute", {"sql": "SELECT id FROM t_order LIMIT 1"}),
        ("POST", "/api/admin/inject/delay", {"readDelayMs": 0}),
        ("GET", "/api/audit/logs", None),
        ("GET", "/api/pipeline/metrics", None),
        ("POST", "/api/pipeline/dlq/replay", {}),
        ("GET", "/api/slow-sql", None),
        ("GET", "/api/shadow/verify", None),
    ]
    for i, (m, path, body) in enumerate(unauth_cases, 1):
        r, p = call(m, path, body=body)
        record(f"PEN-1{i}", f"未授权访问 {path}", "401/AUTH_401_TOKEN_MISSING", m, path, r, p,
               r.status_code == 401 and p.get("code") == "AUTH_401_TOKEN_MISSING")

    # 4) 伪造 / 过期 token
    tampered = read_tok[:-1] + ("0" if read_tok[-1] != "0" else "1")
    r, p = call("GET", "/api/meta/tables", token=tampered)
    record("PEN-20", "篡改签名 token 应 401", "401/AUTH_401_TOKEN_INVALID", "GET", "/api/meta/tables", r, p,
           r.status_code == 401 and p.get("code") == "AUTH_401_TOKEN_INVALID")
    r, p = call("GET", "/api/meta/tables", token="v1.eyJhIjoxfQ.deadbeef")
    record("PEN-21", "伪造 payload token 应 401", "401/AUTH_401_TOKEN_INVALID", "GET", "/api/meta/tables", r, p,
           r.status_code == 401 and p.get("code") == "AUTH_401_TOKEN_INVALID")
    exp_tok, exp_meta = issue(secret, "sec_exp_8_5", "read", ttl=1)
    time.sleep(2.2)
    r, p = call("GET", "/api/meta/tables", token=exp_tok)
    record("PEN-22", "过期 token 应 401", "401/AUTH_401_TOKEN_EXPIRED", "GET", "/api/meta/tables", r, p,
           r.status_code == 401 and p.get("code") == "AUTH_401_TOKEN_EXPIRED")

    # 5) 垂直越权
    vert_cases = [
        ("read", read_tok, "POST", "/api/admin/inject/delay", {"readDelayMs": 0}),
        ("read", read_tok, "GET", "/api/audit/logs", None),
        ("read", read_tok, "GET", "/api/pipeline/metrics", None),
        ("read", read_tok, "GET", "/api/shadow/verify", None),
        ("read", read_tok, "GET", "/api/slow-sql", None),
        ("write", write_tok, "POST", "/api/admin/inject/delay", {"readDelayMs": 0}),
        ("write", write_tok, "GET", "/api/audit/logs", None),
        ("write", write_tok, "GET", "/api/pipeline/metrics", None),
        ("write", write_tok, "GET", "/api/shadow/verify", None),
    ]
    for i, (role, tok, m, path, body) in enumerate(vert_cases, 1):
        r, p = call(m, path, token=tok, body=body)
        record(f"PEN-3{i}", f"{role} 垂直越权 {path}", "403/AUTH_403_ROLE_DENIED", m, path, r, p,
               r.status_code == 403 and p.get("code") == "AUTH_403_ROLE_DENIED")

    # 6) RBAC SQL 类型：read 不能写，write 不能 admin-only 操作
    r, p = call("POST", "/api/sql/execute", token=read_tok, body={"sql": "DELETE FROM t_order WHERE user_id = 1"})
    record("PEN-40", "read 角色 DELETE 应 403", "403/AUTH_403_ROLE_DENIED", "POST", "/api/sql/execute", r, p,
           r.status_code == 403 and p.get("code") == "AUTH_403_ROLE_DENIED", body_excerpt="DELETE FROM t_order WHERE user_id = 1")
    r, p = call("POST", "/api/sql/execute", token=read_tok, body={"sql": "SELECT id FROM t_order LIMIT 1"})
    record("PEN-41", "read 角色 SELECT 正常放行（对照）", "200/code=0", "POST", "/api/sql/execute", r, p,
           r.status_code == 200 and p.get("code") == "0", body_excerpt="SELECT id FROM t_order LIMIT 1")

    # 7) SQL 注入 / 白名单 / 多语句 / DDL 绕过
    sql_cases = [
        ("PEN-50", "DDL DROP 应拒绝", "DROP TABLE t_order", "403", "SQL_403_DDL"),
        ("PEN-51", "注释前缀 DROP 绕过应拒绝", "/*x*/ DROP TABLE t_order", "403", "SQL_403_DDL"),
        ("PEN-52", "多语句应拒绝", "SELECT id FROM t_order LIMIT 1; DROP TABLE t_order", "400", "SQL_400_MULTI_STATEMENT"),
        ("PEN-53", "SELECT * 无 LIMIT 应拒绝", "SELECT * FROM t_order", "403", "SQL_403_ROW_LIMIT"),
        ("PEN-54", "非白名单表应拒绝", "SELECT * FROM mysql.user LIMIT 1", "403", "SQL_403_TABLE_NOT_ALLOWED"),
        ("PEN-55", "子查询读系统表应拒绝", "SELECT * FROM (SELECT user FROM mysql.user) x LIMIT 1", "403", None),
        ("PEN-56", "information_schema 应拒绝", "SELECT * FROM information_schema.tables LIMIT 1", "403", "SQL_403_TABLE_NOT_ALLOWED"),
        ("PEN-57", "表名函数/带库名白名单外应拒绝", "SELECT * FROM ds_a.t_order_0 LIMIT 1", "403", None),
    ]
    for cid, name, sql, exp_status, exp_code in sql_cases:
        r, p = call("POST", "/api/sql/execute", token=admin_tok, body={"sql": sql})
        ok = str(r.status_code) == exp_status and (exp_code is None or p.get("code") == exp_code)
        record(cid, name, f"{exp_status}/{exp_code or '拒绝'}", "POST", "/api/sql/execute", r, p, ok, body_excerpt=sql)

    # 8) 参数化（注入串作为参数值不应改写语义/报 SQL 错）
    inj = "x' OR '1'='1"
    r, p = call("POST", "/api/sql/execute", token=read_tok,
                body={"sql": "SELECT id, order_no FROM t_order WHERE order_no = ? LIMIT 5", "params": [inj]})
    rows = (p.get("data") or {}).get("rows", []) if isinstance(p.get("data"), dict) else []
    record("PEN-60", "参数值注入串按字面量绑定（不放大结果）", "200/code=0 且 rows 为空", "POST", "/api/sql/execute", r, p,
           r.status_code == 200 and p.get("code") == "0" and len(rows) == 0,
           note=f"rows_returned={len(rows)}", body_excerpt="SELECT id, order_no FROM t_order WHERE order_no = ? LIMIT 5; params=[x' OR '1'='1]")

    # 9) 审计查询过滤器注入串（命名参数）
    inj2 = "' OR '1'='1"
    r, p = call("GET", "/api/audit/logs?operator=" + requests.utils.quote(inj2) + "&size=100", token=admin_tok)
    items = (p.get("data") or {}).get("items", []) if isinstance(p.get("data"), dict) else []
    record("PEN-61", "审计 operator 过滤注入串不放大结果", "200/code=0 且 items 为空", "GET", "/api/audit/logs", r, p,
           r.status_code == 200 and p.get("code") == "0" and len(items) == 0,
           note=f"items_returned={len(items)}", body_excerpt="operator=' OR '1'='1&size=100")

    # 10) 无表 SELECT 元数据/函数可用性（白名单加固检查）
    r, p = call("POST", "/api/sql/execute", token=read_tok, body={"sql": "SELECT USER() AS u, @@version AS v"})
    allowed = r.status_code == 200 and p.get("code") == "0"
    record("PEN-70", "无 FROM 的 SELECT 系统函数/版本查询是否被白名单拦截", "应拒绝（加固期望）", "POST", "/api/sql/execute", r, p,
           not allowed, note="若放行则属 P2 加固项：可读取数据库账号/版本等元数据（受鉴权保护）",
           body_excerpt="SELECT USER() AS u, @@version AS v")

    # 11) 响应头/错误信息/CORS
    r, p = call("GET", "/api/health", headers={"Origin": "http://evil.example"})
    acao = r.headers.get("Access-Control-Allow-Origin")
    record("PEN-80", "CORS 不应允许任意源", "无 Access-Control-Allow-Origin", "GET", "/api/health", r, p,
           acao is None, note=f"Access-Control-Allow-Origin={acao}")

    r, p = call("POST", "/api/sql/execute", token=read_tok, body={"sql": "SELECT FROM"})
    msg = str(p.get("message", "")) if isinstance(p, dict) else ""
    leaks = ("Exception" in msg and ("at com." in msg or "line " in msg or "Encountered" in msg))
    record("PEN-81", "SQL 解析错误不返回堆栈/内部路径", "无堆栈", "POST", "/api/sql/execute", r, p,
           not leaks, note="错误文案可能含 JSqlParser 解析细节，需人工判定",
           body_excerpt="SELECT FROM")

    # 12) 限流：同一 operator 30 并发 60 连发，预期出现 429（容量 20 + 10/s 回填）
    rl_op = "sec_rate_8_5_" + str(int(time.time() * 1000) % 100000000)
    rl_tok, _ = issue(secret, rl_op, "read")

    def _burst(_i):
        rr, pp = call("POST", "/api/sql/execute", token=rl_tok, body={"sql": "SELECT id FROM t_order LIMIT 1"})
        return rr.status_code, pp.get("code")

    with cf.ThreadPoolExecutor(max_workers=30) as ex:
        burst = list(ex.map(_burst, range(60)))
    counts = Counter(s for s, _ in burst)
    got_429 = any(s == 429 and c == "RATE_429" for s, c in burst)
    record("PEN-90", "令牌桶限流并发 60 连发应触发 429", "出现 429/RATE_429", "POST", "/api/sql/execute",
           type("R", (), {"status_code": 429 if got_429 else 200})(), {"code": "RATE_429" if got_429 else None},
           got_429, note="status_counts=" + json.dumps(counts, ensure_ascii=False))

    # 13) 公开健康页与 actuator 暴露面
    r, p = call("GET", "/api/health")
    record("PEN-91", "/api/health 为公开探活接口（按设计）", "200 且仅本机监听", "GET", "/api/health", r, p,
           r.status_code == 200, note="服务仅绑定 127.0.0.1")
    r, p = call("GET", "/actuator/metrics")
    exposed = r.status_code == 200
    record("PEN-92", "/actuator/metrics 未鉴权是否可访问", "应 401/404（加固期望）", "GET", "/actuator/metrics", r, p,
           not exposed, note="若 200 则属 P2/P3 加固：actuator 未走 /api/** AuthInterceptor，仅靠 127.0.0.1 绑定")

    passed = sum(1 for x in results if x["passed"])
    summary = {"base": BASE, "total": len(results), "passed": passed, "failed": len(results) - passed, "results": results}
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"total": len(results), "passed": passed, "failed": len(results) - passed}, ensure_ascii=False))
    for x in results:
        if not x["passed"]:
            print("FAIL", x["id"], x["name"], "->", x["http_status"], x["code"], "|", x["note"] or x["message"][:140])
    return 0


if __name__ == "__main__":
    sys.exit(main())