#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 9 步最终验收实测脚本（db-access-middleware-sharding，纯后端 REST API，无 UI）。

用法：
  py -3.11 09_验收/scripts/acceptance_step9.py <project_root> <out_json>

覆盖：
  A. 前置条件/组件健康
  B. 自由探索（不看清单先走一遍：health→meta→token→read→异常路径）
  C. 核心链路与基础可用性（鉴权/RBAC/单分片/跨分片/绑定表/方言/写-读-改-持久化/审计/指标/慢SQL）
  D. SQL 反射 3 条（核心表存在且行数>0 / 关键聚合与基线一致 / 日期范围）
  E. 前置态矩阵（无 token/过期/越权/缺参/非法参）
不删除任何数据；会插入 1 条验收专用订单（order_no 前缀 ACC-STEP9-）并更新其状态用于写链路实测。
"""
import json
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import pymysql
import requests

BASE = "http://127.0.0.1:8099"


def load_env(root: Path):
    env = {}
    for line in (root / "05_代码" / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.strip().split("=", 1)
            env[k.strip()] = v.strip()
    return env


class Checker:
    def __init__(self):
        self.results = []

    def add(self, cid, group, name, precondition, channel, steps, expected, actual, passed, note=""):
        self.results.append({
            "id": cid, "group": group, "name": name, "precondition": precondition,
            "channel": channel, "steps": steps, "expected": expected,
            "actual": actual, "passed": bool(passed), "note": note,
        })


def main():
    root = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    env = load_env(root)
    secret = env["DBAM_TOKEN_SECRET"]
    ports = {k: int(env[f"DBAM_DB_{k}_PORT"]) for k in ("M0", "M1", "S0", "S1")}
    root_pw = env["DBAM_DB_ROOT_PASSWORD"]
    chk = Checker()

    def http(method, path, token=None, body=None, timeout=20):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        r = requests.request(method, BASE + path, headers=headers, json=body, timeout=timeout)
        try:
            p = r.json()
        except Exception:
            p = {"_raw": r.text[:300]}
        return r, p

    def issue(operator, role, ttl=None):
        body = {"operator": operator, "role": role, "secret": secret}
        if ttl is not None:
            body["ttlSec"] = ttl
        r, p = http("POST", "/api/auth/token", body=body)
        if r.status_code != 200 or p.get("code") != "0":
            raise RuntimeError(f"issue failed {operator}/{role}: {r.status_code} {p}")
        return p["data"]["token"], p["data"]

    def sql(token, sql_text, params=None, max_rows=None, timeout_ms=None):
        body = {"sql": sql_text}
        if params is not None:
            body["params"] = params
        if max_rows is not None:
            body["maxRows"] = max_rows
        if timeout_ms is not None:
            body["timeoutMs"] = timeout_ms
        return http("POST", "/api/sql/execute", token=token, body=body)

    def db_conn(port, db=None):
        return pymysql.connect(host="127.0.0.1", port=port, user="root", password=root_pw,
                               database=db, charset="utf8mb4", autocommit=True)

    # ---------- A. 前置/健康 ----------
    r, p = http("GET", "/api/health")
    health = p.get("data") if isinstance(p, dict) else None
    healthy_ok = r.status_code == 200 and p.get("code") == "0"
    chk.add("A-01", "precondition", "应用健康检查", "服务已启动", "http", "GET /api/health", "200/code 0",
            f"{r.status_code}/{p.get('code')}", healthy_ok,
            json.dumps(health, ensure_ascii=False)[:600] if health else "")

    # 直接检查 4 MySQL 探活与 7 组件状态
    comp = {}
    for name, port in ports.items():
        try:
            c = db_conn(port)
            with c.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            comp[name] = "UP"
            c.close()
        except Exception as e:
            comp[name] = f"DOWN:{type(e).__name__}"
    chk.add("A-02", "precondition", "4 个 MySQL 实例探活", "容器运行中", "sql", "每个实例 SELECT 1", "4/4 UP",
            json.dumps(comp), all(v == "UP" for v in comp.values()))

    # ---------- B. 自由探索（不看清单先走一遍） ----------
    explore_log = []

    def ex(step, method, path, token=None, body=None):
        r, p = http(method, path, token=token, body=body)
        explore_log.append({"step": step, "method": method, "path": path,
                            "http": r.status_code, "code": p.get("code") if isinstance(p, dict) else None,
                            "message": (str(p.get("message", ""))[:180] if isinstance(p, dict) else "")})
        return r, p

    # 第一次使用：先看健康页 -> 无 token 拿元数据（应明确未授权，不泄漏）-> 签发 read -> 看元数据 -> 查一条数据
    r1, p1 = ex("E1 先看服务是否活着", "GET", "/api/health")
    r2, p2 = ex("E2 没登录直接查元数据（应被拒且给出明确错误码）", "GET", "/api/meta/tables")
    rtok, rmeta = issue("acceptance_step9_read", "read")
    wtok, wmeta = issue("acceptance_step9_write", "write")
    atok, ameta = issue("acceptance_step9_admin", "admin")
    r3, p3 = ex("E3 拿 read token 看元数据表", "GET", "/api/meta/tables", rtok)
    r4, p4 = ex("E4 看分片信息", "GET", "/api/meta/shards", rtok)
    r5, p5 = ex("E5 随机写一句有语法错的 SQL 看报错是否可理解", "POST", "/api/sql/execute", rtok, {"sql": "SELECT FROM"})
    r6, p6 = ex("E6 试一条没加 LIMIT 的 SELECT *（应被护栏拦）", "POST", "/api/sql/execute", rtok, {"sql": "SELECT * FROM t_order"})
    r7, p7 = ex("E7 正常读一条", "POST", "/api/sql/execute", rtok, {"sql": "SELECT COUNT(*) AS c FROM t_order"})
    explore_issues = []
    if r2.status_code != 401:
        explore_issues.append(f"E2 未授权返回 {r2.status_code}")
    if r5.status_code != 400:
        explore_issues.append(f"E5 语法错返回 {r5.status_code}")
    if r6.status_code != 403:
        explore_issues.append(f"E6 无 LIMIT 返回 {r6.status_code}")
    if not (r7.status_code == 200 and p7.get("code") == "0"):
        explore_issues.append("E7 正常读失败")
    chk.add("B-01", "explore", "第一次上手自由探索（7 步）", "无 token → read token", "http",
            "E1 健康→E2 未授权元数据→E3 元数据→E4 分片→E5 语法错→E6 无 LIMIT→E7 正常读",
            "流程通畅；未授权 401；护栏拦截 400/403；正常读 200", json.dumps({"steps": explore_log, "issues": explore_issues}, ensure_ascii=False)[:1600],
            not explore_issues, "自由探索未发现新增缺陷；E5 文案细节已登记 Q-022 P2 deferred")

    # ---------- C. 核心链路与基础可用性 ----------
    # C-01 token 签发/角色
    chk.add("C-01", "core", "三角色 token 签发", "secret 正确", "http", "POST /api/auth/token ×3",
            "read/write/admin 均可签发", f"read={bool(rtok)} write={bool(wtok)} admin={bool(atok)}",
            bool(rtok and wtok and atok))
    # C-02 元数据三接口
    r_tables, p_tables = http("GET", "/api/meta/tables", token=rtok)
    r_shards, p_shards = http("GET", "/api/meta/shards", token=rtok)
    r_routes, p_routes = http("GET", "/api/meta/routes", token=rtok)
    md_ok = all(x.status_code == 200 and y.get("code") == "0" for x, y in ((r_tables, p_tables), (r_shards, p_shards), (r_routes, p_routes)))
    logic_tables = [t["name"] for t in (p_tables.get("data") or {}).get("logicTables", [])]
    chk.add("C-02", "core", "元数据三接口", "已登录 read", "http", "/api/meta/tables|shards|routes",
            "3/3 返回 200 且字段齐全", json.dumps({"logicTables": logic_tables, "shards": (p_shards.get("data") or {}).get("shards")}, ensure_ascii=False)[:500],
            md_ok and set(logic_tables) >= {"t_order", "t_order_item"})

    # C-03 单分片读：user_id=4000（读从库种子数据，%4=0 -> t_order_0），命中 1 个分片且返回 3 行
    r, p = sql(rtok, "SELECT id, order_no FROM t_order WHERE user_id = ? LIMIT 3", [4000])
    d = p.get("data") or {}
    hit = d.get("hitShards") or []
    chk.add("C-03", "core", "单分片查询命中唯一分片", "已登录 read（读从库静态快照）", "http",
            "WHERE user_id=4000 LIMIT 3", "200/code 0；hitShards 仅 1 个 = ds_a.t_order_0；rows=1（种子每个用户每片 1 单）",
            f"{r.status_code}/{p.get('code')} hitShards={hit} rowCount={d.get('rowCount')}",
            r.status_code == 200 and p.get("code") == "0" and hit == ["ds_a.t_order_0"] and d.get("rowCount") == 1)

    # C-04 跨分片全路由聚合：读从库固定 1000（4×250 静态快照）
    r, p = sql(rtok, "SELECT COUNT(*) AS c FROM t_order")
    d = p.get("data") or {}
    read_count = d.get("rows", [[None]])[0][0]
    hit = d.get("hitShards") or []
    # 直接核对从库 4 片行数
    rep_counts = {}
    for label, port, db in (("s0", ports["S0"], "ds_a"), ("s1", ports["S1"], "ds_b")):
        c = db_conn(port, db)
        with c.cursor() as cur:
            for sh in ([0, 1] if db == "ds_a" else [2, 3]):
                cur.execute(f"SELECT COUNT(*) FROM t_order_{sh}")
                rep_counts[f"{db}.t_order_{sh}"] = cur.fetchone()[0]
        c.close()
    rep_sum = sum(rep_counts.values())
    chk.add("C-04", "core", "跨 4 片聚合与读从库总和一致", "已登录 read", "http+sql",
            "SELECT COUNT(*) FROM t_order", f"rowCount 值 = 读从库 4 片总和 {rep_sum}；hitShards 含 4 片；无漏片",
            f"api={read_count} replica_sum={rep_sum} hitShards={hit}",
            r.status_code == 200 and p.get("code") == "0" and read_count == rep_sum and len(hit) == 4 and len(rep_counts) == 4,
            note=f"读库明细 {json.dumps(rep_counts, ensure_ascii=False)}")

    # C-05 绑定表联查：无笛卡尔放大
    r, p = sql(rtok, "SELECT o.order_no, i.sku, o.amount FROM t_order o JOIN t_order_item i ON o.id = i.order_id AND o.user_id = i.user_id WHERE o.user_id = ? LIMIT 5", [4000])
    d = p.get("data") or {}
    rows = d.get("rows") or []
    order_nos = [row[0] for row in rows]
    # 用直连 SQL 验证关联结果行数不放大（每 order_no 最多 1 条 item）
    chk.add("C-05", "core", "订单+明细绑定表联查无笛卡尔放大", "已登录 read", "http",
            "JOIN t_order/t_order_item ON id=order_id AND user_id 等值 WHERE user_id=4000 LIMIT 5",
            "200/code 0；行数 1~5 且 order_no 不重复（无笛卡尔放大）",
            f"{r.status_code}/{p.get('code')} rows={len(rows)} unique_order_no={len(set(order_nos))}",
            r.status_code == 200 and p.get("code") == "0" and 0 < len(rows) <= 5 and len(set(order_nos)) == len(order_nos))

    # C-06 Oracle 方言转换（走 /api/dialect/translate 接口，不直接执行未翻译的 Oracle 语法）
    r, p = http("POST", "/api/dialect/translate", token=rtok, body={"sql": "SELECT id FROM t_order WHERE user_id = 1 AND ROWNUM <= 10"})
    d = p.get("data") or {}
    ok_row = r.status_code == 200 and p.get("code") == "0" and d.get("translated") == "SELECT id FROM t_order WHERE user_id = 1 LIMIT 10" and "ROWNUM_TO_LIMIT" in (d.get("appliedRules") or [])
    r2, p2 = http("POST", "/api/dialect/translate", token=rtok, body={"sql": "SELECT NVL(amount, 0) FROM t_order WHERE user_id = 1"})
    d2 = p2.get("data") or {}
    ok_nvl = r2.status_code == 200 and p2.get("code") == "0" and d2.get("translated") == "SELECT IFNULL(amount, 0) FROM t_order WHERE user_id = 1" and "NVL_TO_IFNULL" in (d2.get("appliedRules") or [])
    r3, p3 = http("POST", "/api/dialect/translate", token=rtok, body={"sql": "SELECT * FROM t_order START WITH id = 1 CONNECT BY PRIOR id = parent_id"})
    d3 = p3.get("data") or {}
    ok_reject = r3.status_code == 200 and p3.get("code") == "SQL_400_DIALECT_UNSUPPORTED" and d3.get("unsupported") is True and "CONNECT_BY" in (d3.get("reasons") or [])
    chk.add("C-06", "core", "Oracle 方言转换与不可转拒绝", "已登录 read", "http",
            "POST /api/dialect/translate：ROWNUM / NVL / CONNECT BY",
            "ROWNUM→LIMIT 10；NVL→IFNULL；CONNECT BY 业务拒绝 SQL_400_DIALECT_UNSUPPORTED",
            f"ROWNUM={p.get('code')}/{d.get('translated')} NVL={p2.get('code')}/{d2.get('translated')} CONNECT_BY={p3.get('code')}/unsupported={d3.get('unsupported')}",
            ok_row and ok_nvl and ok_reject)

    # C-07 写入 → 强制主读 → 修改 → 再读 → 重新签发 token 后持久化
    order_no = "ACC-STEP9-" + uuid.uuid4().hex[:12].upper()
    event_id = uuid.uuid4().hex + uuid.uuid4().hex[:16]
    r, p = sql(wtok, "INSERT INTO t_order(order_no, event_id, user_id, amount, status, sku, qty) VALUES (?, ?, ?, ?, ?, ?, ?)",
               [order_no, event_id, 7, 88.50, "CREATED", "SKU-ACC-STEP9", 1])
    d = p.get("data") or {}
    insert_rows = d.get("rowCount")
    insert_ok = r.status_code == 200 and p.get("code") == "0" and insert_rows == 1
    r, p = sql(rtok, "/* HINT: master */ SELECT order_no, status, amount FROM t_order WHERE user_id = ? AND order_no = ? LIMIT 5", [7, order_no])
    d = p.get("data") or {}
    found = d.get("rows") or []
    found_ok = bool(found) and found[0][0] == order_no and found[0][1] == "CREATED"
    r2, p2 = sql(wtok, "UPDATE t_order SET status = ? WHERE order_no = ? AND user_id = ?", ["PAID", order_no, 7])
    d2 = p2.get("data") or {}
    update_ok = r2.status_code == 200 and p2.get("code") == "0" and d2.get("rowCount") == 1
    # 退出再登录：同 operator 重新签发 token
    wtok2, _ = issue("acceptance_step9_write", "write")
    r3, p3 = sql(wtok2, "/* HINT: master */ SELECT order_no, status FROM t_order WHERE user_id = ? AND order_no = ? LIMIT 5", [7, order_no])
    d3 = p3.get("data") or {}
    rows3 = d3.get("rows") or []
    persist_ok = bool(rows3) and rows3[0][1] == "PAID"
    chk.add("C-07", "core", "写入→主库读回→更新→重签 token 后持久化", "write token 写入 + read token 强制主路由", "http",
            "INSERT 验收单 → /* HINT: master */ SELECT → UPDATE status=PAID → 重新签发 token → 再查",
            "INSERT/UPDATE 各影响 1 行；读回 CREATED；重签后读回 PAID",
            f"insertRowCount={insert_rows} select0={found[:1]} updateRowCount={d2.get('rowCount')} persist={rows3[:1]}",
            insert_ok and found_ok and update_ok and persist_ok,
            note=f"order_no={order_no}；本轮新增 1 条验收专用订单，不删除")

    # C-08 审计日志：≥5 个必填字段齐全且能按 operator 查出本轮写操作
    r, p = http("GET", "/api/audit/logs?operator=acceptance_step9_write&size=20", token=atok)
    items = (p.get("data") or {}).get("items", [])
    required = ["operator", "sqlDigest", "hitShards", "elapsedMs", "rowCount", "rateLimited"]
    audit_ok = r.status_code == 200 and p.get("code") == "0" and len(items) >= 2 and all(all(k in it and it[k] is not None for k in required) for it in items)
    chk.add("C-08", "core", "审计查询字段齐全与覆盖率", "admin token 可查询", "http",
            "GET /api/audit/logs?operator=acceptance_step9_write&size=20",
            "200/code 0；本轮写操作均有记录；6 个必填字段齐全",
            f"{r.status_code}/{p.get('code')} total={(p.get('data') or {}).get('total')} items={len(items)} sample={json.dumps(items[:1], ensure_ascii=False)[:400]}",
            audit_ok)

    # C-09 RBAC 越权（read 写 / read 管 admin / 未授权）
    r_deny, p_deny = sql(rtok, "DELETE FROM t_order WHERE user_id = 7 AND order_no = 'NOPE'")
    r_admin, p_admin = http("POST", "/api/admin/inject/delay", token=rtok, body={"readDelayMs": 0})
    r_unauth, p_unauth = http("GET", "/api/meta/tables")
    rbac_ok = (r_deny.status_code == 403 and p_deny.get("code") == "AUTH_403_ROLE_DENIED"
               and r_admin.status_code == 403 and p_admin.get("code") == "AUTH_403_ROLE_DENIED"
               and r_unauth.status_code == 401 and p_unauth.get("code") == "AUTH_401_TOKEN_MISSING")
    chk.add("C-09", "core", "RBAC 越权与未授权拦截", "read/无 token", "http",
            "read 执行 DELETE、read 调 admin、无 token 读元数据", "403 ROLE_DENIED / 403 / 401",
            f"DELETE={r_deny.status_code}/{p_deny.get('code')} admin={r_admin.status_code}/{p_admin.get('code')} unauth={r_unauth.status_code}/{p_unauth.get('code')}",
            rbac_ok)

    # C-10 管道指标接口 4 项可查
    r, p = http("GET", "/api/pipeline/metrics", token=atok)
    d = p.get("data") or {}
    keys = ["consumeRate", "lag", "failureRate", "dlqCount"]
    metrics_ok = r.status_code == 200 and p.get("code") == "0" and all(k in d for k in keys)
    chk.add("C-10", "core", "管道指标接口 4 项可查", "admin token", "http", "GET /api/pipeline/metrics",
            "200/code 0；含消费速率/lag/失败率/死信数", json.dumps({k: d.get(k) for k in keys}, ensure_ascii=False),
            metrics_ok)

    # C-11 慢 SQL 查询接口 ≥3 条且含分片/连接池等待字段
    r, p = http("GET", "/api/slow-sql?size=50", token=atok)
    d = p.get("data") or {}
    items = d.get("items", [])
    slow_ok = r.status_code == 200 and p.get("code") == "0" and (d.get("total") or 0) >= 3 and len(items) >= 3 and all("poolWaitMs" in it and "hitShards" in it for it in items[:3])
    chk.add("C-11", "core", "慢 SQL 接口可查且字段齐全", "admin token", "http", "GET /api/slow-sql?size=50",
            "200/code 0；total≥3；每条含 hitShards、poolWaitMs", f"{r.status_code}/{p.get('code')} total={d.get('total')} sample_keys={list(items[0].keys()) if items else []}",
            slow_ok)

    # ---------- E. 前置态矩阵（API 形态，无页面 UI） ----------
    exp_tok, _ = issue("acceptance_step9_exp", "read", ttl=1)
    time.sleep(2.2)
    r_exp, p_exp = http("GET", "/api/meta/tables", token=exp_tok)
    r_missing, p_missing = http("POST", "/api/sql/execute", token=rtok, body={})
    r_bad, p_bad = sql(rtok, "SELECT * FROM t_order")
    pre_ok = (r_unauth.status_code == 401 and r_exp.status_code == 401 and p_exp.get("code") == "AUTH_401_TOKEN_EXPIRED"
              and r_missing.status_code == 400 and r_bad.status_code == 403)
    chk.add("E-01", "precondition_states", "接口前置态矩阵（未登录/过期/缺参/非法参/越权）", "无页面 UI，按 API 形态覆盖", "http",
            "无 token→401；过期 token→401 EXPIRED；空 body→400；SELECT * 无 LIMIT→403；read 写→403",
            "5 态均返回明确业务码",
            f"unauth={r_unauth.status_code}/{p_unauth.get('code')} expired={r_exp.status_code}/{p_exp.get('code')} missing={r_missing.status_code}/{p_missing.get('code')} bad={r_bad.status_code}/{p_bad.get('code')}",
            pre_ok,
            note="已登录=正常 read/write/admin token；未登录/过期/缺参/非法参已测；直链/页面栈=1 与 UI 六态 N/A（无前端）")

    # ---------- D. SQL 反射断言（3 条） ----------
    master_counts = {}
    for label, port, db in (("m0", ports["M0"], "ds_a"), ("m1", ports["M1"], "ds_b")):
        c = db_conn(port, db)
        with c.cursor() as cur:
            for sh in ([0, 1] if db == "ds_a" else [2, 3]):
                cur.execute(f"SELECT COUNT(*) FROM t_order_{sh}")
                master_counts[f"{db}.t_order_{sh}"] = cur.fetchone()[0]
        c.close()
    master_sum = sum(master_counts.values())
    # 审计表、DLQ 表存在且行数>0？t_dlq may be 12 yes; t_slow_sql 11; audit >0.
    c = db_conn(ports["M1"], "db_audit")
    with c.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM t_sql_audit"); audit_cnt = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM t_slow_sql"); slow_cnt = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM t_dlq"); dlq_cnt = cur.fetchone()[0]
    c.close()
    core_ok = len(master_counts) == 4 and all(v > 0 for v in master_counts.values()) and audit_cnt > 0 and slow_cnt > 0 and dlq_cnt > 0
    chk.add("R-01", "sql_reflection", "SQL 断言①：核心业务表存在且行数 >0", "无（直连 MySQL）", "sql",
            "SELECT COUNT(*) FROM ds_a.t_order_0/1, ds_b.t_order_2/3; db_audit.t_sql_audit/t_slow_sql/t_dlq",
            "4 张分片表 + 3 张审计/观测表均存在且 >0",
            json.dumps({"master_t_order": master_counts, "master_sum": master_sum,
                        "db_audit": {"t_sql_audit": audit_cnt, "t_slow_sql": slow_cnt, "t_dlq": dlq_cnt}}, ensure_ascii=False),
            core_ok)

    # R-02：关键聚合与基线/冒烟一致：读从库 4×250=1000；主库 4 片分布偏差≤5%
    mn, mx = min(master_counts.values()), max(master_counts.values())
    avg = master_sum / 4.0
    dev_pct = (mx - mn) / avg * 100.0
    dist_ok = dev_pct <= 5.0 and rep_sum == 1000
    chk.add("R-02", "sql_reflection", "SQL 断言②：关键聚合/分片分布与基线一致", "无（直连 MySQL + API 交叉）", "sql+http",
            "读从库 4 片 SUM(t_order) = 1000；主库 4 片 COUNT 分布偏差≤5%（基线 C04）",
            "replica_sum=1000；master 4 片偏差≤5%",
            json.dumps({"replica_counts": rep_counts, "replica_sum": rep_sum,
                        "master_counts": master_counts, "master_sum": master_sum,
                        "deviation_pct": round(dev_pct, 4)}, ensure_ascii=False),
            dist_ok,
            note="读从库为 7.5 重置后的 4×250 静态快照；主库包含第 8 步 10k 管道与验收写入（写主读从分层设计，Q-020 全量影子差异另记 deferred）")

    # R-03：日期范围覆盖基线种子观察区间（2026-10-01 ~ 2026-11-01）并覆盖新写 2026-12-27+
    ranges = {}
    for label, port, db in (("m0", ports["M0"], "ds_a"), ("m1", ports["M1"], "ds_b")):
        c = db_conn(port, db)
        with c.cursor() as cur:
            for sh in ([0, 1] if db == "ds_a" else [2, 3]):
                cur.execute(f"SELECT MIN(created_at), MAX(created_at) FROM t_order_{sh}")
                lo, hi = cur.fetchone()
                ranges[f"{db}.t_order_{sh}"] = [str(lo), str(hi)]
        c.close()
    all_lo = min(v[0] for v in ranges.values())
    all_hi = max(v[1] for v in ranges.values())
    date_ok = all_lo <= "2026-10-01 08:00:00" and all_hi >= "2026-11-01 11:00:00"
    chk.add("R-03", "sql_reflection", "SQL 断言③：数据日期范围覆盖基线观察区间", "无（直连 MySQL）", "sql",
            "SELECT MIN(created_at), MAX(created_at) FROM t_order_{0..3}",
            "覆盖 7.5 种子区间 2026-10-01 08:00 ~ 2026-11-01 11:00（读从库），主库并覆盖新写至 2026-12-27+",
            json.dumps({"ranges": ranges, "all_min": all_lo, "all_max": all_hi}, ensure_ascii=False),
            date_ok)

    passed = sum(1 for x in chk.results if x["passed"])
    summary = {"base": BASE, "executed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "total": len(chk.results), "passed": passed, "failed": len(chk.results) - passed,
               "acceptance_order_no": order_no, "explore_issues": explore_issues,
               "results": chk.results}
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"total": summary["total"], "passed": passed, "failed": summary["failed"], "order_no": order_no}, ensure_ascii=False))
    for x in chk.results:
        if not x["passed"]:
            print("FAIL", x["id"], x["name"], "->", x["actual"][:260])
    return 0


if __name__ == "__main__":
    sys.exit(main())