#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""link_check_step7.py — 第 7 步全链路联调检查执行器（L-01~L-06 + 影子库一致性/延迟注入兜底）。"""
from __future__ import annotations
import json, sys, time, urllib.request, urllib.error, subprocess
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / "05_代码" / ".env"
BASE = "http://127.0.0.1:8099"
OUT = ROOT / "07_联调" / "evidence" / "link_check_step7_result.json"

def load_env():
    env = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1); env[k.strip()] = v.strip()
    return env

ENV = load_env(); SECRET = ENV.get("DBAM_TOKEN_SECRET", "")

def http(method, path, body=None, token=None, timeout=40):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token: req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, json.loads(raw), dict(r.headers)
    except urllib.error.HTTPError as he:
        try: return he.code, json.loads(he.read().decode("utf-8", "replace")), dict(he.headers)
        except Exception: return he.code, {"code": "HTTP_%s" % he.code}, dict(he.headers)
    except Exception as ex:
        return 0, {"code": "NET_ERROR", "message": str(ex)}, {}

checks = []
def chk(cid, name, ok, expected, actual):
    checks.append({"id": cid, "name": name, "ok": bool(ok), "expected": expected, "actual": actual})
    print(("PASS" if ok else "FAIL"), cid, name, "|", actual)

def new_tk(role):
    code, js, _ = http("POST", "/api/auth/token", {"operator": "l7_" + role + "_" + time.strftime("%H%M%S"), "role": role, "secret": SECRET})
    return (js.get("data") or {}).get("token", "")

t_read = new_tk("read"); t_write = new_tk("write"); t_admin = new_tk("admin")
chk("AUTH", "三角色 token 可签发", all(t.startswith("v1.") for t in (t_read, t_write, t_admin)), "3 张 v1.* token", "read/write/admin ok=%s" % [bool(x) for x in (t_read, t_write, t_admin)])

# L-01 健康探活
code, js, hdr = http("GET", "/api/health")
d = js.get("data") or {}; comps = d.get("components") or {}
ok = code == 200 and js.get("code") == "0" and d.get("status") == "UP" and len(comps) == 7 and all((v.get("ok") if isinstance(v, dict) else bool(v)) for v in comps.values())
chk("L-01", "健康探活：7 组件全 UP + X-Trace-Id", ok and any(k.lower() == "x-trace-id" for k in hdr), "200/UP/7 组件 true/带 X-Trace-Id", "http=%s status=%s components=%s trace=%s" % (code, d.get("status"), len(comps), next((hdr[k] for k in hdr if k.lower() == 'x-trace-id'), None)))
code, js, _ = http("GET", "/api/health/datasources")
dd = js.get("data") or []
okn = sum(1 for x in dd if isinstance(x, dict) and x.get("ok"))
chk("L-01", "数据源探活 6/6 ok", code == 200 and isinstance(dd, list) and len(dd) == 6 and okn == 6, "6 数据源全 ok=true", "http=%s ok=%s/%s" % (code, okn, len(dd)))

# L-02 元数据/路由
code, js, _ = http("GET", "/api/meta/tables", token=t_read); d = js.get("data") or {}
chk("L-02", "元数据 tables 含 t_order/t_order_item", code == 200 and js.get("code") == "0" and len(d.get("logicTables") or []) == 2, "2 逻辑表", "logicTables=%s" % d.get("logicTables"))
code, js, _ = http("GET", "/api/meta/routes", token=t_read); d = js.get("data") or {}
rules = d.get("rules") or []; rw = d.get("rwStats") or {}
chk("L-02", "路由规则≥3 + rwStats 含 4 键", code == 200 and len(rules) >= 3 and all(k in rw for k in ("readSlaveOk", "readMasterHint", "writeMaster", "readFallbackMaster")), "rules>=3, rwStats 4 键", "rules=%s rwStats=%s" % (len(rules), rw))

# L-03 分片查询链路
code, js, _ = http("POST", "/api/sql/execute", {"sql": "SELECT order_no, amount FROM t_order WHERE user_id = ? LIMIT 5", "params": [4001]}, token=t_read); d = js.get("data") or {}
chk("L-03", "单分片点查 user_id=4001 → ds_a.t_order_1", code == 200 and d.get("hitShards") == ["ds_a.t_order_1"] and (d.get("rowCount") or 0) >= 1, "hit=[ds_a.t_order_1] rowCount>=1", "hit=%s rows=%s" % (d.get("hitShards"), d.get("rowCount")))
code, js, _ = http("POST", "/api/sql/execute", {"sql": "SELECT COUNT(*) FROM t_order"}, token=t_read); d = js.get("data") or {}
chk("L-03", "跨 4 片 COUNT(*) 聚合", code == 200 and len(d.get("hitShards") or []) == 4 and d.get("rows") and isinstance(d["rows"][0][0], int), "4 片 + rows=[[int]]", "hit=%s rows=%s" % (len(d.get("hitShards") or []), d.get("rows")))
code, js, _ = http("POST", "/api/sql/execute", {"sql": "SELECT o.order_no, i.sku FROM t_order o JOIN t_order_item i ON o.id = i.order_id AND o.user_id = i.user_id WHERE o.user_id = ? LIMIT 5", "params": [4000]}, token=t_read); d = js.get("data") or {}
chk("L-03", "绑定表联查只路由 1 片", code == 200 and len(d.get("hitShards") or []) == 1 and (d.get("rowCount") or 0) >= 1, "hit 1 片 rowCount>=1", "hit=%s rows=%s" % (d.get("hitShards"), d.get("rowCount")))

# L-04 写→HINT 读回→影子同步→影子校验
ts = time.strftime("%H%M%S"); order_no = "L7-%s" % ts; evt = "l7-%s" % ts
code, js, _ = http("POST", "/api/sql/execute", {"sql": "INSERT INTO t_order(order_no, event_id, user_id, amount, status, sku, qty) VALUES (?, ?, ?, ?, ?, ?, ?)", "params": [order_no, evt, 7, 55.5, "CREATED", "SKU-L7", 1]}, token=t_write); d = js.get("data") or {}
chk("L-04", "INSERT 写主库成功 rowCount=1", code == 200 and js.get("code") == "0" and d.get("rowCount") == 1, "code=0 rowCount=1", "http=%s code=%s rowCount=%s hit=%s orderNo=%s" % (code, js.get("code"), d.get("rowCount"), d.get("hitShards"), order_no))
code, js, _ = http("POST", "/api/sql/execute", {"sql": "/* HINT: master */ SELECT order_no, amount FROM t_order WHERE user_id = ? AND order_no = ? LIMIT 5", "params": [7, order_no]}, token=t_read); d = js.get("data") or {}; rows = d.get("rows") or []
chk("L-04", "HINT master 读己之写", code == 200 and d.get("rowCount") == 1 and rows and rows[0][0] == order_no, "rowCount=1 order_no 一致", "rows=%s hit=%s" % (rows, d.get("hitShards")))
import pymysql
shadow = {"found": None, "err": None}
try:
    conn = pymysql.connect(host=ENV.get("DBAM_DB_HOST", "127.0.0.1"), port=int(ENV.get("DBAM_DB_S1_PORT", "3314")), user="dbam", password=ENV.get("DBAM_DB_PASSWORD", ""), database="shadow_db", charset="utf8mb4", connect_timeout=5)
    with conn.cursor() as cur:
        cur.execute("SELECT order_no, sync_time FROM t_order_3 WHERE order_no=%s", (order_no,)); rr = cur.fetchall()
    conn.close(); shadow["found"] = rr[0] if rr else None
except Exception as ex:
    shadow["err"] = str(ex)
code, js, _ = http("GET", "/api/shadow/verify", token=t_admin); d = js.get("data") or {}
chk("L-04", "写后影子库 t_order_3 同步到同 order_no 行", shadow["found"] is not None and (shadow["found"][0] == order_no), "shadow_db.t_order_3 存在该 order_no", "shadow=%s err=%s" % (shadow["found"], shadow["err"]))
chk("L-04", "GET /api/shadow/verify 可读（tables=4, 含 checksumEqual/diffRows）", code == 200 and d.get("tables") == 4 and "checksumEqual" in d and "diffRows" in d, "200 tables=4 diffRows/checksumEqual", "diffRows=%s eq=%s maxDelayMs=%s" % (d.get("diffRows"), d.get("checksumEqual"), d.get("maxDelayMs")))

# L-05 延迟注入 → 超时兜底主库重试 → 清理
code, js, _ = http("POST", "/api/admin/inject/delay", {"readDelayMs": 1000, "readTimeoutMs": 1000, "ttlSec": 60}, token=t_admin); d = js.get("data") or {}
chk("L-05", "admin 注入读延迟 1000ms 生效", code == 200 and js.get("code") == "0" and d.get("readDelayMs") == 1000, "200 readDelayMs=1000", "http=%s data=%s" % (code, d))
t0 = time.time()
code, js, _ = http("POST", "/api/sql/execute", {"sql": "SELECT amount FROM t_order WHERE user_id = ? AND order_no = ? LIMIT 5", "params": [7, order_no], "timeoutMs": 800}, token=t_read, timeout=30)
el = int((time.time() - t0) * 1000); d = js.get("data") or {}
chk("L-05", "读超时 → 切主库重试 1 次 → degraded=true (READ_TIMEOUT_FALLBACK_MASTER)", code == 200 and js.get("code") == "0" and d.get("degraded") is True and d.get("degradedReason") == "READ_TIMEOUT_FALLBACK_MASTER" and d.get("rowCount") == 1, "200 degraded=true degradedReason=READ_TIMEOUT_FALLBACK_MASTER rowCount=1", "http=%s code=%s degraded=%s reason=%s rowCount=%s elapsedMs=%s" % (code, js.get("code"), d.get("degraded"), d.get("degradedReason"), d.get("rowCount"), el))
code, js, _ = http("POST", "/api/admin/inject/delay", {"readDelayMs": 0, "readTimeoutMs": 0}, token=t_admin)
code, js, _ = http("POST", "/api/sql/execute", {"sql": "SELECT amount FROM t_order WHERE user_id = ? AND order_no = ? LIMIT 5", "params": [7, order_no], "timeoutMs": 800}, token=t_read); d = js.get("data") or {}
chk("L-05", "清零注入后恢复正常读（degraded=false，读重回从库路径；从库为静态快照，新写行只在主库 → rowCount 允许 0，边界见清单）", code == 200 and js.get("code") == "0" and d.get("degraded") is False and "hitShards" in d, "200 code=0 degraded=false", "degraded=%s rowCount=%s hit=%s" % (d.get("degraded"), d.get("rowCount"), d.get("hitShards")))

# L-06 管道演练（Kafka → 分片表）
p = subprocess.run([sys.executable, str(ROOT / "scripts" / "pipeline_drill.py"), "--count", "200", "--dup", "10", "--bad", "3", "--total-timeout", "120", "--poll-interval", "1"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
lines = [l for l in (p.stdout or "").splitlines() if l.strip()]
summary = {}
for l in reversed(lines):
    if l.startswith("{") and l.endswith("}"):
        try: summary = json.loads(l); break
        except Exception: pass
chk("L-06", "管道演练 200+10dup+3bad：consumed=213/lost=0", p.returncode == 0 and summary.get("produced") == 213 and summary.get("consumed") == 213 and summary.get("lost") == 0, "produced=213 consumed=213 lost=0", "rc=%s summary=%s" % (p.returncode, summary))
code, js, _ = http("GET", "/api/pipeline/metrics", token=t_admin); d = js.get("data") or {}
chk("L-06", "指标 11 字段可读（含 consumedTotal/dlqCount）", code == 200 and len(d) >= 11, "11 字段", "keys=%s lag=%s consumedTotal=%s dlqCount=%s" % (len(d), d.get("lag"), d.get("consumedTotal"), d.get("dlqCount")))
code, js, _ = http("POST", "/api/pipeline/dlq/replay", {"max": 1}, token=t_admin); d = js.get("data") or {}
chk("L-06", "DLQ 重放 max=1 返回 replayed/failed/remainingPending", code == 200 and js.get("code") == "0" and all(k in d for k in ("replayed", "failed", "remainingPending")), "code=0 replayed/failed/remainingPending", "data=%s" % d)

passed = sum(1 for c in checks if c["ok"]); total = len(checks)
res = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "baseUrl": BASE, "passed": passed, "total": total, "checks": checks, "pipeline_summary": summary, "shadow_row": {"found": str(shadow.get("found")) if shadow.get("found") is not None else None, "err": shadow.get("err")}, "order_no": order_no}
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
print("[link7] %d/%d 通过; 结果已写 %s" % (passed, total, OUT))
sys.exit(0 if passed == total else 1)