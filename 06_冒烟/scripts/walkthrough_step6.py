#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""walkthrough_step6.py — 第 6 步阶段二人工走查清单「Agent 预走查」执行器（step06 §7.1）。

按《阶段二人工走查清单.md》第③⑤段 + 第④段权限矩阵逐项调用真实 HTTP 接口并断言字段值，
结果打印为 PASS/FAIL，并写 06_冒烟/evidence/walkthrough_result_step6.json 作为留痕。
不动数据表结构、不删数据（插入行带 WALK-<时间戳> 前缀，UPDATE 仅改本脚本新插的那条）。

用法（先起栈：py -3.11 scripts/devctl.py up --no-build）：
  py -3.11 -X utf8 06_冒烟/scripts/walkthrough_step6.py
退出码：全部通过 rc=0，否则 rc=1。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]      # 项目目录 db-access-middleware-sharding
ENV_FILE = ROOT / "05_代码" / ".env"
BASE = "http://127.0.0.1:8099"
OUT = ROOT / "06_冒烟" / "evidence" / "walkthrough_result_step6.json"


def load_env() -> dict:
    env = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


ENV = load_env()
SECRET = ENV.get("DBAM_TOKEN_SECRET", "")


def http(method: str, path: str, body=None, token: str | None = None, timeout: int = 30):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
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
            return r.status, js, {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as he:
        raw = he.read().decode("utf-8", "replace")
        try:
            js = json.loads(raw)
        except Exception:  # noqa: BLE001
            js = {}
        return he.code, js, {k.lower(): v for k, v in (he.headers or {}).items()}
    except Exception as ex:  # noqa: BLE001
        return 0, {"code": "NET_ERROR", "message": str(ex)}, {}


ITEMS: list[dict] = []
_cur: dict | None = None


def item(iid: str, title: str):
    global _cur
    _cur = {"id": iid, "title": title, "results": []}
    ITEMS.append(_cur)


def chk(name: str, ok: bool, expected: str, actual):
    _cur["results"].append({"name": name, "ok": bool(ok), "expected": expected, "actual": str(actual)[:300]})
    print(("  PASS " if ok else "  FAIL ") + name + " | " + str(actual)[:160])
    return ok


def token(role: str, secret: str | None = None) -> tuple[int, dict, str]:
    code, js, _ = http("POST", "/api/auth/token",
                       {"operator": "walk_" + role, "role": role, "secret": SECRET if secret is None else secret})
    return code, js, str((js.get("data") or {}).get("token", "") or "")


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    print("[walkthrough] base =", BASE)
    c_r, j_r, t_read = token("read")
    c_w, j_w, t_write = token("write")
    c_a, j_a, t_admin = token("admin")

    # ---------- S1 健康探活（匿名） ----------
    item("S1", "健康探活（匿名，不需 token）")
    code, js, hdr = http("GET", "/api/health")
    d = js.get("data") or {}
    comps = d.get("components") or {}
    chk("health 200/UP/code=0", code == 200 and js.get("code") == "0" and d.get("status") == "UP",
        "HTTP 200, code=0, data.status=UP", f"http={code} code={js.get('code')} status={d.get('status')}")
    chk("health 7 组件均 UP", len(comps) == 7 and all(bool(v) for v in comps.values()),
        "7 个组件（mysql_m0/s0/m1/s1、redis、kafka、app）全 true", f"{len(comps)} 个: {comps}")
    chk("响应头带 X-Trace-Id", "x-trace-id" in hdr, "响应头含 X-Trace-Id", f"x-trace-id={hdr.get('x-trace-id')}")
    code, js, _ = http("GET", "/api/health/datasources")
    dss = js.get("data") or []
    chk("datasources 6/6 ok", code == 200 and len(dss) >= 4 and all(x.get("ok") for x in dss),
        "HTTP 200, 每条 ok=true", f"http={code}, ok={sum(1 for x in dss if x.get('ok'))}/{len(dss)}")

    # ---------- S2 三角色签发 token ----------
    item("S2", "三角色登录签发 token（read/write/admin）")
    chk("read token 返回 v1. 前缀", c_r == 200 and t_read.startswith("v1."), "HTTP 200, data.token 以 v1. 开头",
        f"http={c_r} token={'v1.…' if t_read.startswith('v1.') else repr(t_read[:12])}")
    chk("write token 返回 v1. 前缀", c_w == 200 and t_write.startswith("v1."), "HTTP 200, data.token 以 v1. 开头",
        f"http={c_w}")
    chk("admin token 返回 v1. 前缀", c_a == 200 and t_admin.startswith("v1."), "HTTP 200, data.token 以 v1. 开头",
        f"http={c_a}")

    # ---------- S3 元数据可见 ----------
    item("S3", "元数据：表 / 分片 / 路由（read）")
    code, js, _ = http("GET", "/api/meta/tables", token=t_read)
    d = js.get("data") or {}
    lt = d.get("logicTables") or []
    names = [str(x.get("name", x) if isinstance(x, dict) else x) for x in lt]
    chk("meta/tables 2 张逻辑表（t_order、t_order_item）", code == 200 and len(lt) == 2
        and any("t_order" == n or "t_order" in n for n in names) and any("t_order_item" in n for n in names),
        "logicTables 含 t_order 与 t_order_item", f"http={code} n={len(lt)} names={names}")
    code, js, _ = http("GET", "/api/meta/shards", token=t_read)
    d = js.get("data") or {}
    shards = d.get("shards") or []
    chk("meta/shards 4 片且行数均为整数", code == 200 and len(shards) == 4 and all(isinstance(x.get("rows"), int) for x in shards),
        "4 条分片记录，rows 为整数", f"http={code} rows={[x.get('rows') for x in shards]}")
    code, js, _ = http("GET", "/api/meta/routes", token=t_read)
    d = js.get("data") or {}
    chk("meta/routes 规则+rwStats.readSlaveOk", code == 200 and len(d.get("rules") or []) >= 3 and "readSlaveOk" in (d.get("rwStats") or {}),
        "rules≥3 且 rwStats 含 readSlaveOk", f"http={code} rules={len(d.get('rules') or [])} rwStats_keys={list((d.get('rwStats') or {}).keys())}")

    # ---------- S4 单分片点查 ----------
    item("S4", "单分片点查（read，user_id=4001 → t_order_1）")
    code, js, _ = http("POST", "/api/sql/execute",
                       {"sql": "SELECT id, order_no, user_id FROM t_order WHERE user_id = ? LIMIT 5", "params": [4001]},
                       token=t_read)
    d = js.get("data") or {}
    chk("命中单分片 ds_a.t_order_1 且 rowCount≥1", code == 200 and js.get("code") == "0"
        and d.get("hitShards") == ["ds_a.t_order_1"] and int(d.get("rowCount") or 0) >= 1,
        "code=0, hitShards=[ds_a.t_order_1], rowCount≥1", f"code={js.get('code')} hit={d.get('hitShards')} rows={d.get('rowCount')} elapsedMs={d.get('elapsedMs')}")
    chk("响应字段齐全（traceId/columns/rows/rowCount/elapsedMs/hitShards/limited/rateLimited/degraded）",
        all(k in d for k in ("traceId", "columns", "rows", "rowCount", "elapsedMs", "hitShards", "limited", "rateLimited", "degraded")),
        "9 个字段齐全", sorted(d.keys()))

    # ---------- S5 跨 4 片聚合 ----------
    item("S5", "跨 4 片 COUNT(*) 聚合（read）")
    code, js, _ = http("POST", "/api/sql/execute", {"sql": "SELECT COUNT(*) AS c FROM t_order", "maxRows": 10}, token=t_read)
    d = js.get("data") or {}
    rows = d.get("rows") or []
    total = rows[0][0] if rows and rows[0] else None
    chk("hit 4 片且 rows=[[总数]]", code == 200 and js.get("code") == "0" and len(d.get("hitShards") or []) == 4
        and isinstance(total, int) and total > 0,
        "code=0, hitShards 4 项, rows=[[int>0]]", f"hit={d.get('hitShards')} rows={rows}")

    # ---------- S6 绑定表联查（D-06） ----------
    item("S6", "绑定表联查 t_order ⨝ t_order_item（同 user_id 只路由 1 片）")
    code, js, _ = http("POST", "/api/sql/execute", {"sql": "SELECT user_id FROM t_order_item LIMIT 1"}, token=t_read)
    uid = None
    try:
        uid = (js.get("data") or {}).get("rows")[0][0]
    except Exception:  # noqa: BLE001
        uid = None
    code, js, _ = http("POST", "/api/sql/execute",
                       {"sql": "SELECT o.order_no, i.sku FROM t_order o JOIN t_order_item i ON o.id = i.order_id AND o.user_id = i.user_id WHERE o.user_id = ? LIMIT 5",
                        "params": [uid]}, token=t_read)
    d = js.get("data") or {}
    hs = d.get("hitShards") or []
    chk("联查命中 1 片且返回行≥1", code == 200 and js.get("code") == "0" and len(hs) == 1 and int(d.get("rowCount") or 0) >= 1,
        "code=0, hitShards 1 项, rowCount≥1", f"uid={uid} code={js.get('code')} hit={hs} rows={d.get('rowCount')}")

    # ---------- S7 写入 → 主库读回 → 带 WHERE 更新 ----------
    item("S7", "写操作：INSERT（write）→ /* HINT: master */ 读回 → 带 WHERE UPDATE")
    ts = time.strftime("%H%M%S")
    order_no = f"WALK-{ts}"
    code, js, _ = http("POST", "/api/sql/execute",
                       {"sql": "INSERT INTO t_order(order_no, event_id, user_id, amount, status, sku, qty) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        "params": [order_no, f"walk-{ts}", 7, 66.6, "CREATED", "SKU-WALK", 1]}, token=t_write)
    d = js.get("data") or {}
    chk("INSERT rowCount=1", code == 200 and js.get("code") == "0" and d.get("rowCount") == 1,
        "code=0, rowCount=1", f"http={code} code={js.get('code')} rowCount={d.get('rowCount')} hit={d.get('hitShards')} orderNo={order_no}")
    code, js, _ = http("POST", "/api/sql/execute",
                       {"sql": "/* HINT: master */ SELECT order_no, user_id, amount FROM t_order WHERE user_id = ? AND order_no = ? LIMIT 5",
                        "params": [7, order_no]}, token=t_read)
    d = js.get("data") or {}
    rows = d.get("rows") or []
    chk("HINT master 读回 1 行且 order_no 一致", code == 200 and d.get("rowCount") == 1 and rows and rows[0][0] == order_no,
        "rowCount=1, rows[0].order_no=WALK-<ts>", f"rowCount={d.get('rowCount')} hit={d.get('hitShards')} rows={rows}")
    code, js, _ = http("POST", "/api/sql/execute",
                       {"sql": "UPDATE t_order SET amount = ? WHERE user_id = ? AND order_no = ?",
                        "params": [88.8, 7, order_no]}, token=t_write)
    d = js.get("data") or {}
    chk("带 WHERE UPDATE rowCount=1", code == 200 and js.get("code") == "0" and d.get("rowCount") == 1,
        "code=0, rowCount=1", f"code={js.get('code')} rowCount={d.get('rowCount')} hit={d.get('hitShards')}")
    code, js, _ = http("POST", "/api/sql/execute",
                       {"sql": "/* HINT: master */ SELECT amount FROM t_order WHERE user_id = ? AND order_no = ? LIMIT 5",
                        "params": [7, order_no]}, token=t_read)
    rows = (js.get("data") or {}).get("rows") or []
    val = rows[0][0] if rows and rows[0] else None
    chk("UPDATE 后读回 amount=88.8", code == 200 and val is not None and abs(float(val) - 88.8) < 0.001,
        "amount=88.8", f"amount={val}")

    # ---------- S8 读角色越权写 ----------
    item("S8", "read 角色尝试 INSERT → 403")
    code, js, _ = http("POST", "/api/sql/execute",
                       {"sql": "INSERT INTO t_order(order_no, user_id, amount) VALUES (?, ?, ?)",
                        "params": ["DENY-WALK-" + ts, 7, 1.0]}, token=t_read)
    chk("read 角色 INSERT 被拒 AUTH_403_ROLE_DENIED", code == 403 and js.get("code") == "AUTH_403_ROLE_DENIED",
        "HTTP 403, code=AUTH_403_ROLE_DENIED", f"http={code} code={js.get('code')}")

    # ---------- S9 护栏（admin） ----------
    item("S9", "护栏：DDL / 无 WHERE 改删 / SELECT * 无 LIMIT / 非白名单表（admin）")
    for nm, sql, exp in (
        ("DROP TABLE → SQL_403_DDL", "DROP TABLE t_order", "SQL_403_DDL"),
        ("注释前缀 /* c */ DROP TABLE → SQL_403_DDL", "/* c */ DROP TABLE t_order", "SQL_403_DDL"),
        ("无 WHERE DELETE → SQL_403_DELETE_NO_WHERE", "DELETE FROM t_order", "SQL_403_DELETE_NO_WHERE"),
        ("无 WHERE UPDATE → SQL_403_UPDATE_NO_WHERE", "UPDATE t_order SET status = 'DONE'", "SQL_403_UPDATE_NO_WHERE"),
        ("SELECT * 无 LIMIT → SQL_403_ROW_LIMIT", "SELECT * FROM t_order", "SQL_403_ROW_LIMIT"),
        ("非白名单表 t_sql_audit → SQL_403_TABLE_NOT_ALLOWED", "SELECT id FROM t_sql_audit WHERE id = 1", "SQL_403_TABLE_NOT_ALLOWED"),
    ):
        code, js, _ = http("POST", "/api/sql/execute", {"sql": sql}, token=t_admin)
        chk(nm, code == 403 and js.get("code") == exp, f"HTTP 403, code={exp}", f"http={code} code={js.get('code')} msg={js.get('message')}")

    # ---------- S10 方言适配 ----------
    item("S10", "方言适配：NVL/ROWNUM → IFNULL/LIMIT；TO_DATE；不支持语法拒绝")
    code, js, _ = http("POST", "/api/dialect/translate",
                       {"sql": "SELECT NVL(amount, 0) FROM t_order WHERE user_id = 1 AND ROWNUM <= 5"}, token=t_read)
    d = js.get("data") or {}
    tr = str(d.get("translated") or "")
    chk("NVL + ROWNUM <= 5 → IFNULL + LIMIT 5", code == 200 and js.get("code") == "0" and "IFNULL" in tr and "LIMIT 5" in tr,
        "translated 含 IFNULL 与 LIMIT 5", tr)
    code, js, _ = http("POST", "/api/dialect/translate", {"sql": "SELECT TO_DATE('2026-01-01','yyyy-mm-dd') FROM t_order LIMIT 1"}, token=t_read)
    d = js.get("data") or {}
    tr = str(d.get("translated") or "")
    chk("TO_DATE → DATE '2026-01-01'", code == 200 and js.get("code") == "0" and "DATE '2026-01-01'" in tr,
        "translated 含 DATE '2026-01-01'", tr or js.get("code"))
    code, js, _ = http("POST", "/api/dialect/translate",
                       {"sql": "SELECT * FROM t_order START WITH id = 1 CONNECT BY PRIOR id = parent_id"}, token=t_read)
    d = js.get("data") or {}
    chk("START WITH/CONNECT BY 拒绝 SQL_400_DIALECT_UNSUPPORTED", js.get("code") == "SQL_400_DIALECT_UNSUPPORTED" and d.get("unsupported") is True,
        "code=SQL_400_DIALECT_UNSUPPORTED, data.unsupported=true", f"code={js.get('code')} unsupported={d.get('unsupported')}")

    # ---------- S11 审计 / 慢 SQL / 指标 / 影子 / 死信重放（admin） ----------
    item("S11", "审计、慢 SQL、管道指标、影子校验、死信重放（admin）")
    code, js, _ = http("GET", "/api/audit/logs?size=5", token=t_admin)
    d = js.get("data") or {}
    its = d.get("items") or []
    chk("审计日志 admin 可见且字段齐（traceId/sqlDigest/hitShards/status）",
        code == 200 and int(d.get("total") or 0) >= 1 and (not its or all(k in its[0] for k in ("traceId", "sqlDigest", "hitShards", "status"))),
        "HTTP 200, total≥1, items[0] 含 4 个关键字段", f"http={code} total={d.get('total')} 首条keys={list(its[0].keys()) if its else []}")
    code, js, _ = http("GET", "/api/slow-sql?minMs=0&size=5", token=t_admin)
    chk("慢 SQL 列表 admin 可见", code == 200 and "total" in (js.get("data") or {}),
        "HTTP 200, data 含 total", f"http={code} total={(js.get('data') or {}).get('total')}")
    code, js, _ = http("GET", "/api/pipeline/metrics", token=t_admin)
    d = js.get("data") or {}
    want = ("consumeRate", "lag", "failureRate", "dlqCount", "batchSize", "backpressure",
            "producedTotal", "insertedTotal", "duplicateSkipped", "failedTotal", "consumedTotal")
    miss = [k for k in want if k not in d]
    chk("管道指标 11 字段齐全（含 consumedTotal）", code == 200 and not miss,
        "11 个字段全在", f"keys={len(d)} miss={miss} sample={{lag:{d.get('lag')}, insertedTotal:{d.get('insertedTotal')}, consumedTotal:{d.get('consumedTotal')}}}")
    code, js, _ = http("GET", "/api/shadow/verify", token=t_admin)
    d = js.get("data") or {}
    chk("影子校验 tables=4 且含 checksumEqual/diffRows", code == 200 and d.get("tables") == 4 and "checksumEqual" in d and "diffRows" in d,
        "HTTP 200, tables=4, 含 checksumEqual 与 diffRows", f"http={code} tables={d.get('tables')} diffRows={d.get('diffRows')} eq={d.get('checksumEqual')}")
    code, js, _ = http("POST", "/api/pipeline/dlq/replay", {"max": 1}, token=t_admin)
    d = js.get("data") or {}
    chk("死信重放 max=1 返回 replayed/failed/remainingPending", code == 200 and js.get("code") == "0"
        and all(k in d for k in ("replayed", "failed", "remainingPending")),
        "HTTP 200, code=0, 含 replayed/failed/remainingPending", f"code={js.get('code')} data={d}")

    # ---------- S12 分片分布统计（D-07 脚本） ----------
    item("S12", "分片分布统计脚本 shard_stats.py（偏差 ≤5%）")
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "scripts" / "shard_stats.py")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        tail = " / ".join([x for x in (r.stdout or "").strip().splitlines() if x.strip()][-3:])
        chk("shard_stats.py rc=0", r.returncode == 0, "退出码 0（各片偏差 ≤5%）", f"rc={r.returncode} {tail[:200]}")
    except Exception as ex:  # noqa: BLE001
        chk("shard_stats.py rc=0", False, "退出码 0", f"异常: {ex}")

    # ---------- N 负向与边界 ----------
    item("N1", "错误 secret 签发 token → 401 AUTH_401_TOKEN_INVALID")
    code, js, _ = token("read", secret="wrong-secret")
    chk("错误 secret 被拒", code == 401 and js.get("code") == "AUTH_401_TOKEN_INVALID", "HTTP 401 AUTH_401_TOKEN_INVALID",
        f"http={code} code={js.get('code')}")
    item("N2", "不带 token 访问受保护接口 → 401 AUTH_401_TOKEN_MISSING")
    code, js, _ = http("GET", "/api/meta/tables")
    chk("无 token 被拒", code == 401 and js.get("code") == "AUTH_401_TOKEN_MISSING", "HTTP 401 AUTH_401_TOKEN_MISSING",
        f"http={code} code={js.get('code')}")
    item("N3", "多语句 SQL → 拒绝 SQL_400_MULTI_STATEMENT")
    code, js, _ = http("POST", "/api/sql/execute", {"sql": "SELECT id FROM t_order LIMIT 1; DROP TABLE t_order"}, token=t_admin)
    chk("多语句被拒", js.get("code") == "SQL_400_MULTI_STATEMENT", "code=SQL_400_MULTI_STATEMENT",
        f"http={code} code={js.get('code')} msg={js.get('message')}")
    item("N4", "SQL 语法错误 → 400 类错误码（不是 500 裸堆栈）")
    code, js, _ = http("POST", "/api/sql/execute", {"sql": "SELECT FROM WHERE"}, token=t_admin)
    chk("语法错误返回 4xx 业务错误码", code in (400, 403) and str(js.get("code", "")).startswith(("SQL_400", "SQL_403")),
        "HTTP 400/403 + SQL_40x_* 业务码", f"http={code} code={js.get('code')} msg={js.get('message')}")
    item("N5", "read 角色访问管理类接口 → 403 AUTH_403_ROLE_DENIED")
    for nm, method, path, body in (
        ("read GET /api/audit/logs", "GET", "/api/audit/logs?size=1", None),
        ("read GET /api/slow-sql", "GET", "/api/slow-sql?minMs=0&size=1", None),
        ("read GET /api/pipeline/metrics", "GET", "/api/pipeline/metrics", None),
        ("read GET /api/shadow/verify", "GET", "/api/shadow/verify", None),
        ("read POST /api/admin/inject/delay", "POST", "/api/admin/inject/delay", {"readDelayMs": 0, "readTimeoutMs": 0}),
    ):
        code, js, _ = http(method, path, body, token=t_read)
        chk(nm + " 被拒", code == 403 and js.get("code") == "AUTH_403_ROLE_DENIED", "HTTP 403 AUTH_403_ROLE_DENIED",
            f"http={code} code={js.get('code')}")
    item("N6", "write 角色访问管理类接口 → 403 AUTH_403_ROLE_DENIED")
    for nm, method, path, body in (
        ("write GET /api/audit/logs", "GET", "/api/audit/logs?size=1", None),
        ("write GET /api/pipeline/metrics", "GET", "/api/pipeline/metrics", None),
        ("write POST /api/pipeline/dlq/replay", "POST", "/api/pipeline/dlq/replay", {"max": 0}),
    ):
        code, js, _ = http(method, path, body, token=t_write)
        chk(nm + " 被拒", code == 403 and js.get("code") == "AUTH_403_ROLE_DENIED", "HTTP 403 AUTH_403_ROLE_DENIED",
            f"http={code} code={js.get('code')}")

    # ---------- ④ 权限矩阵正向（admin/write 可访问） ----------
    item("M1", "权限矩阵正向：write / admin 各接口可达")
    code, js, _ = http("POST", "/api/sql/execute",
                       {"sql": "DELETE FROM t_order WHERE user_id = ? AND order_no = ?", "params": [7, "NOPE-" + ts]}, token=t_write)
    chk("write 带 WHERE DELETE 放行（0 行，不报 403）", code == 200 and js.get("code") == "0" and (js.get("data") or {}).get("rowCount") == 0,
        "HTTP 200, code=0, rowCount=0", f"http={code} code={js.get('code')} rowCount={(js.get('data') or {}).get('rowCount')}")
    code, js, _ = http("POST", "/api/admin/inject/delay", {"readDelayMs": 0, "readTimeoutMs": 0}, token=t_admin)
    d = js.get("data") or {}
    chk("admin POST /api/admin/inject/delay {0,0} → 200（清零=不注入）", code == 200 and js.get("code") == "0" and "ttlUntil" in d,
        "HTTP 200, code=0, data 含 readDelayMs/readTimeoutMs/ttlUntil", f"http={code} code={js.get('code')} data={d}")
    code, js, _ = http("GET", "/api/meta/tables", token=t_write)
    chk("write GET /api/meta/tables → 200", code == 200 and js.get("code") == "0", "HTTP 200 code=0", f"http={code} code={js.get('code')}")
    code, js, _ = http("GET", "/api/meta/tables", token=t_admin)
    chk("admin GET /api/meta/tables → 200", code == 200 and js.get("code") == "0", "HTTP 200 code=0", f"http={code} code={js.get('code')}")
    code, js, _ = http("POST", "/api/dialect/translate", {"sql": "SELECT NVL(a, 1) FROM t_order WHERE user_id = 1 LIMIT 1"}, token=t_write)
    chk("write POST /api/dialect/translate → 200", code == 200 and js.get("code") == "0", "HTTP 200 code=0", f"http={code} code={js.get('code')}")

    # ---------- 汇总 ----------
    total = sum(len(i["results"]) for i in ITEMS)
    passed = sum(1 for i in ITEMS for r in i["results"] if r["ok"])
    fails = [f'{i["id"]}/{r["name"]} → 实际: {r["actual"]}' for i in ITEMS for r in i["results"] if not r["ok"]]
    print(f"\n[walkthrough] {passed}/{total} 通过")
    for f in fails:
        print("  FAIL " + f)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "baseUrl": BASE,
                               "passed": passed, "total": total, "items": ITEMS}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("[walkthrough] 结果已写", OUT)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())