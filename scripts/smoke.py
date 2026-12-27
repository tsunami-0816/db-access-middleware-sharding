#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""smoke.py — 后端冒烟断言（T-27 / T-26 / C08、C10–C15、C20、C21，20 条断言）。

用法：
  py -3.11 scripts/smoke.py                      # 默认 http://127.0.0.1:8099，secret 读 05_代码/.env 的 DBAM_TOKEN_SECRET
  py -3.11 scripts/smoke.py --out 06_冒烟/evidence/smoke_result.json
输出：每条 PASS/FAIL + 末行汇总；全部通过 rc=0，否则 rc=1；结果 JSON 落盘作冒烟证据。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / "05_代码" / ".env"


def load_env() -> dict:
    env = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def http(method: str, url: str, body=None, token: str | None = None, timeout: int = 20):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                js = json.loads(raw)
            except Exception:  # noqa: BLE001
                js = {}
            return r.status, js, dict(r.headers)
    except urllib.error.HTTPError as he:
        raw = he.read().decode("utf-8", "replace")
        try:
            js = json.loads(raw)
        except Exception:  # noqa: BLE001
            js = {}
        return he.code, js, dict(he.headers or {})
    except Exception as ex:  # noqa: BLE001
        return 0, {"code": "NET_ERROR", "message": str(ex)}, {}


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8099")
    ap.add_argument("--out", default="06_冒烟/evidence/smoke_result.json")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    env = load_env()
    secret = env.get("DBAM_TOKEN_SECRET", "")
    results = []

    def check(name, ok, detail=""):
        results.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
        print(("  PASS " if ok else "  FAIL ") + name + ((" | " + str(detail)[:160]) if detail else ""))
        return ok

    def token(op: str, role: str):
        code, js, _ = http("POST", base + "/api/auth/token", {"operator": op, "role": role, "secret": secret})
        return code, js, (js.get("data") or {}).get("token", "")

    # 1-2 健康
    code, js, hdr = http("GET", base + "/api/health")
    d = js.get("data") or {}
    check("health_200_UP", code == 200 and d.get("status") == "UP", f"code={code} status={d.get('status')} code_field={js.get('code')}")
    check("health_has_7_components", len(d.get("components") or {}) == 7, list((d.get("components") or {}).keys()))
    check("trace_header_present", "x-trace-id" in {k.lower() for k in hdr}, "X-Trace-Id")
    code, js, _ = http("GET", base + "/api/health/datasources")
    dss = js.get("data") or []
    mysql_ok = [x for x in dss if str(x.get("name", "")).startswith("m") or str(x.get("name", "")).startswith("s")]
    check("datasources_4_mysql_ok", code == 200 and len([x for x in dss if x.get("ok")]) >= 4, f"code={code} ok={sum(1 for x in dss if x.get('ok'))}/{len(dss)}")

    # 3 签发 token
    c_r, j_r, t_read = token("smoke_read", "read")
    c_w, j_w, t_write = token("smoke_write", "write")
    c_a, j_a, t_admin = token("smoke_admin", "admin")
    check("token_issue_three_roles", c_r == 200 and c_w == 200 and c_a == 200 and all(t.startswith("v1.") for t in (t_read, t_write, t_admin)),
          f"read={c_r} write={c_w} admin={c_a}")
    code, js, _ = http("POST", base + "/api/auth/token", {"operator": "x", "role": "read", "secret": "wrong-secret"})
    check("token_wrong_secret_401", code == 401 and js.get("code") == "AUTH_401_TOKEN_INVALID", f"code={code} body={js.get('code')}")
    code, js, _ = http("GET", base + "/api/meta/tables")
    check("auth_missing_401", code == 401 and js.get("code") == "AUTH_401_TOKEN_MISSING", f"code={code} body={js.get('code')}")

    # 4 元数据
    code, js, _ = http("GET", base + "/api/meta/tables", token=t_read)
    d = js.get("data") or {}
    check("meta_tables_2_logic", code == 200 and len(d.get("logicTables") or []) == 2, f"code={code} n={len(d.get('logicTables') or [])}")
    code, js, _ = http("GET", base + "/api/meta/shards", token=t_read)
    d = js.get("data") or {}
    shards = d.get("shards") or []
    check("meta_shards_4", code == 200 and len(shards) == 4 and all(isinstance(x.get("rows"), int) for x in shards),
          [x.get("rows") for x in shards])
    code, js, _ = http("GET", base + "/api/meta/routes", token=t_read)
    d = js.get("data") or {}
    check("meta_routes_rules_rwstats", code == 200 and len(d.get("rules") or []) >= 3 and "readSlaveOk" in (d.get("rwStats") or {}),
          f"rules={len(d.get('rules') or [])}")

    # 5 执行（读 / 跨片 / 写 / 越权 / 闸门）
    ts = time.strftime("%H%M%S")
    code, js, _ = http("POST", base + "/api/sql/execute",
                       {"sql": "SELECT id, order_no, user_id FROM t_order WHERE user_id = ? LIMIT 5", "params": [4001]}, token=t_read)
    d = js.get("data") or {}
    check("execute_single_shard_select", code == 200 and js.get("code") == "0" and d.get("hitShards") == ["ds_a.t_order_1"] and d.get("rowCount", 0) >= 1,
          f"code={code} hit={d.get('hitShards')} rows={d.get('rowCount')} elapsed={d.get('elapsedMs')}")
    check("execute_resp_5_fields", all(k in d for k in ("columns", "rows", "elapsedMs", "hitShards", "rateLimited", "limited")), list(d.keys()))
    code, js, _ = http("POST", base + "/api/sql/execute", {"sql": "SELECT COUNT(*) AS c FROM t_order", "maxRows": 10}, token=t_read)
    d = js.get("data") or {}
    check("execute_cross_shard_count", code == 200 and js.get("code") == "0" and len(d.get("hitShards") or []) == 4,
          f"hit={d.get('hitShards')} rows={d.get('rows')}")
    order_no = f"SMOKE-{ts}"
    code, js, _ = http("POST", base + "/api/sql/execute",
                       {"sql": "INSERT INTO t_order(order_no, event_id, user_id, amount, status, sku, qty) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        "params": [order_no, f"smoke-{ts}", 7, 66.6, "CREATED", "SKU-SMOKE", 1]}, token=t_write)
    d = js.get("data") or {}
    check("execute_write_insert", code == 200 and js.get("code") == "0" and d.get("rowCount") == 1, f"code={code} data.code={js.get('code')} rowCount={d.get('rowCount')}")
    # 读己之写：从库是静态快照（无真复制，见 docs/预研笔记.md 读写分离一行）→ 按设计用 /* HINT: master */ 走主库读
    code, js, _ = http("POST", base + "/api/sql/execute",
                       {"sql": "/* HINT: master */ SELECT order_no, user_id FROM t_order WHERE user_id = ? AND order_no = ? LIMIT 5", "params": [7, order_no]}, token=t_read)
    d = js.get("data") or {}
    check("execute_read_back_insert", code == 200 and d.get("rowCount") == 1, f"rowCount={d.get('rowCount')} hit={d.get('hitShards')}")
    code, js, _ = http("POST", base + "/api/sql/execute",
                       {"sql": "INSERT INTO t_order(order_no, user_id, amount) VALUES (?, ?, ?)", "params": ["DENY-" + ts, 7, 1.0]}, token=t_read)
    check("rbac_read_cannot_insert", code == 403 and js.get("code") == "AUTH_403_ROLE_DENIED", f"code={code} body={js.get('code')}")
    code, js, _ = http("POST", base + "/api/sql/execute", {"sql": "DROP TABLE t_order"}, token=t_admin)
    check("guard_ddl_forbidden", code == 403 and js.get("code") == "SQL_403_DDL", f"code={code} body={js.get('code')}")
    code, js, _ = http("POST", base + "/api/sql/execute", {"sql": "DELETE FROM t_order"}, token=t_admin)
    check("guard_delete_no_where", code == 403 and js.get("code") == "SQL_403_DELETE_NO_WHERE", f"code={code} body={js.get('code')}")
    code, js, _ = http("POST", base + "/api/sql/execute", {"sql": "SELECT * FROM t_sql_audit WHERE id = 1"}, token=t_admin)
    check("guard_table_whitelist", code == 403 and js.get("code") == "SQL_403_TABLE_NOT_ALLOWED", f"code={code} body={js.get('code')}")

    # 6 方言
    code, js, _ = http("POST", base + "/api/dialect/translate",
                       {"sql": "SELECT NVL(amount, 0) FROM t_order WHERE user_id = 1 AND ROWNUM <= 5"}, token=t_read)
    d = js.get("data") or {}
    check("dialect_translate_ok", code == 200 and js.get("code") == "0" and "IFNULL" in str(d.get("translated")) and "LIMIT 5" in str(d.get("translated")),
          d.get("translated"))
    code, js, _ = http("POST", base + "/api/dialect/translate",
                       {"sql": "SELECT * FROM t_order START WITH id = 1 CONNECT BY PRIOR id = parent_id"}, token=t_read)
    d = js.get("data") or {}
    check("dialect_reject_unsupported", js.get("code") == "SQL_400_DIALECT_UNSUPPORTED" and d.get("unsupported") is True, f"code={code} body={js.get('code')}")

    # 7 审计 / 指标 / 慢 SQL / 影子
    code, js, _ = http("GET", base + "/api/audit/logs?size=5", token=t_admin)
    d = js.get("data") or {}
    items = d.get("items") or []
    check("audit_logs_admin", code == 200 and d.get("total", 0) >= 1 and (not items or all(k in items[0] for k in ("traceId", "sqlDigest", "hitShards", "status"))),
          f"total={d.get('total')}")
    code, js, _ = http("GET", base + "/api/audit/logs?size=5", token=t_read)
    check("audit_logs_read_forbidden", code == 403 and js.get("code") == "AUTH_403_ROLE_DENIED", f"code={code}")
    code, js, _ = http("GET", base + "/api/pipeline/metrics", token=t_admin)
    d = js.get("data") or {}
    check("pipeline_metrics_4_keys", code == 200 and all(k in d for k in ("consumeRate", "lag", "failureRate", "dlqCount")), list(d.keys())[:6])
    code, js, _ = http("GET", base + "/api/slow-sql?minMs=0&size=5", token=t_admin)
    check("slow_sql_api", code == 200 and "total" in (js.get("data") or {}), f"code={code} total={(js.get('data') or {}).get('total')}")
    code, js, _ = http("GET", base + "/api/shadow/verify", token=t_admin)
    d = js.get("data") or {}
    check("shadow_verify_api", code == 200 and d.get("tables") == 4 and "checksumEqual" in d, f"code={code} diffRows={d.get('diffRows')} eq={d.get('checksumEqual')}")

    passed = sum(1 for r in results if r["ok"])
    total = len(results)
    print(f"\n[smoke] {passed}/{total} 通过")
    out = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "baseUrl": base, "passed": passed, "total": total, "results": results}
    outp = Path(args.out)
    if not outp.is_absolute():
        outp = ROOT / args.out
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[smoke] 结果已写 {outp}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())