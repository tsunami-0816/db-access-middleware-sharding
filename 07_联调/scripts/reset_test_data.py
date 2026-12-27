# -*- coding: utf-8 -*-
"""reset_test_data.py — 第 7.5 步测试数据重置（白名单自动放行：仅本项目专属库 ds_a/ds_b/db_audit/shadow_db）
用法：
  py -3.11 07_联调/scripts/reset_test_data.py --backup   # mysqldump 备份到 07_联调/evidence/reset_backup/
  py -3.11 07_联调/scripts/reset_test_data.py --reset    # TRUNCATE 各表 + init_db --seed both + 清 Redis 配额键
  py -3.11 07_联调/scripts/reset_test_data.py --verify   # 统计行数 + utf8mb4 中文探针回读验证
约束：只清本项目 4 库内的表、不删库；不跨项目写库；备份成功才允许 reset。
"""
from __future__ import annotations
import argparse, gzip, json, os, shutil, subprocess, sys, time
from pathlib import Path
import pymysql

PROJ = Path(__file__).resolve().parents[2]
ENV_FILE = PROJ / "05_代码" / ".env"
EVID = PROJ / "07_联调" / "evidence"
BAK = EVID / "reset_backup"
INSTANCES = {
    "m0": {"port": 3311, "container": "dbam-mysql-m0", "dbs": ["ds_a"]},
    "s0": {"port": 3313, "container": "dbam-mysql-s0", "dbs": ["ds_a"]},
    "m1": {"port": 3312, "container": "dbam-mysql-m1", "dbs": ["ds_b", "db_audit"]},
    "s1": {"port": 3314, "container": "dbam-mysql-s1", "dbs": ["ds_b", "shadow_db"]},
}

def load_env():
    env = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1); env[k.strip()] = v.strip()
    return env

ENV = load_env()
ROOT_PWD = ENV.get("DBAM_DB_ROOT_PASSWORD", "")
HOST = ENV.get("DBAM_DB_HOST", "127.0.0.1")

def run(cmd, timeout=180, input_bytes=None):
    return subprocess.run(cmd, input=input_bytes, capture_output=True, timeout=timeout)

def connect(port, db=None):
    return pymysql.connect(host=HOST, port=port, user="root", password=ROOT_PWD, database=db, charset="utf8mb4")

def table_counts():
    out = {}
    for inst, cfg in INSTANCES.items():
        c = connect(cfg["port"])
        try:
            with c.cursor() as cur:
                for db in cfg["dbs"]:
                    cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY table_name", (db,))
                    tables = [r[0] for r in cur.fetchall()]
                    out[f"{inst}.{db}"] = {}
                    for t in tables:
                        cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{t}`")
                        out[f"{inst}.{db}"][t] = int(cur.fetchone()[0])
        finally:
            c.close()
    return out

def backup():
    BAK.mkdir(parents=True, exist_ok=True)
    rec = {}
    for inst, cfg in INSTANCES.items():
        container = cfg["container"]
        for db in cfg["dbs"]:
            tmp_in = f"/tmp/backup_{inst}_{db}.sql"
            sh = (f'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --default-character-set=utf8mb4 '
                  f'--single-transaction --quick {db} > {tmp_in}')
            p = subprocess.run(["docker", "exec", container, "sh", "-c", sh], capture_output=True, timeout=300)
            if p.returncode != 0:
                raise RuntimeError(f"backup {inst}.{db} rc={p.returncode}: {p.stderr.decode('utf-8','replace')[-300:]}")
            tmp_out = BAK / f"{inst}_{db}.sql"
            p2 = subprocess.run(["docker", "cp", f"{container}:{tmp_in}", str(tmp_out)], capture_output=True, timeout=120)
            subprocess.run(["docker", "exec", container, "rm", "-f", tmp_in], capture_output=True, timeout=30)
            if p2.returncode != 0:
                raise RuntimeError(f"docker cp {inst}.{db} rc={p2.returncode}")
            raw_size = tmp_out.stat().st_size
            gz_path = BAK / f"{inst}_{db}.sql.gz"
            with open(tmp_out, "rb") as fi, gzip.open(gz_path, "wb", compresslevel=6) as fo:
                shutil.copyfileobj(fi, fo)
            tmp_out.unlink()
            rec[f"{inst}.{db}"] = {"gz": str(gz_path.relative_to(PROJ)).replace("\\", "/"), "gz_bytes": gz_path.stat().st_size, "raw_bytes": raw_size}
            print(f"[backup] {inst}.{db} raw={raw_size}B gz={gz_path.stat().st_size}B")
    (EVID / "reset_backup_manifest.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec

def reset():
    before = table_counts()
    (EVID / "reset_counts_before.json").write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[reset] before counts:", json.dumps({k: sum(v.values()) for k, v in before.items()}, ensure_ascii=False))
    # 1) TRUNCATE 仅本项目 4 库内的全部表（保留表结构；无 DROP 数据库）
    for inst, cfg in INSTANCES.items():
        c = connect(cfg["port"])
        try:
            with c.cursor() as cur:
                cur.execute("SET FOREIGN_KEY_CHECKS=0")
                for db in cfg["dbs"]:
                    cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY table_name", (db,))
                    tables = [r[0] for r in cur.fetchall()]
                    for t in tables:
                        cur.execute(f"TRUNCATE TABLE `{db}`.`{t}`")
                        print(f"[reset] TRUNCATE {inst}.{db}.{t}")
                cur.execute("SET FOREIGN_KEY_CHECKS=1")
            c.commit()
        finally:
            c.close()
    # 2) 重建最小种子数据（init_db 幂等 + --seed both 四实例同批静态快照）
    p = subprocess.run([sys.executable, str(PROJ / "scripts" / "init_db.py"), "--seed", "both"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    print("[reset] init_db rc=", p.returncode, (p.stdout or "").strip()[-300:], (p.stderr or "").strip()[-300:])
    if p.returncode != 0:
        raise RuntimeError("init_db --seed both failed")
    # 3) 清 Redis 租户配额键 tenant:quota:*
    keys = []
    p = subprocess.run(["docker", "exec", "dbam-redis", "redis-cli", "--scan", "--pattern", "tenant:quota:*"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    if p.returncode == 0:
        keys = [k.strip() for k in (p.stdout or "").splitlines() if k.strip()]
    deleted = 0
    for k in keys:
        q = subprocess.run(["docker", "exec", "dbam-redis", "redis-cli", "DEL", k], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        deleted += int((q.stdout or "0").strip() or 0)
    print(f"[reset] redis tenant:quota:* scanned={len(keys)} deleted={deleted}")
    return {"redis_keys": len(keys), "redis_deleted": deleted}

def verify():
    counts = table_counts()
    (EVID / "reset_counts_after.json").write_text(json.dumps(counts, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = []
    for k in sorted(counts):
        lines.append(f"{k}: " + ", ".join(f"{t}={n}" for t, n in sorted(counts[k].items())))
    # 中文回读探针（强制 --default-character-set=utf8mb4）
    probe = ("INSERT INTO ds_a.t_order_0(id,order_no,user_id,amount,status,sku,qty,created_at) "
             "VALUES(990000001,'中文回读-验证',1,1.00,'CREATED','中文商品-utf8mb4',1,NOW());"
             "SELECT order_no, sku FROM ds_a.t_order_0 WHERE id=990000001;"
             "DELETE FROM ds_a.t_order_0 WHERE id=990000001;"
             "SELECT COUNT(*) FROM ds_a.t_order_0;")
    sh = f'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" --default-character-set=utf8mb4 -N -e "{probe}" ds_a'
    p = subprocess.run(["docker", "exec", "dbam-mysql-m0", "sh", "-c", sh], capture_output=True, timeout=60)
    out = p.stdout.decode("utf-8", "replace").strip()
    err = p.stderr.decode("utf-8", "replace").strip()
    lines.append("chinese_probe_rc=" + str(p.returncode))
    lines.append("chinese_probe_stdout=" + out)
    if err:
        lines.append("chinese_probe_stderr_tail=" + err[-200:])
    ok_cn = "中文回读-验证" in out and "中文商品-utf8mb4" in out and "??" not in out and "???" not in out
    lines.append("chinese_readback_ok=" + str(ok_cn))
    (EVID / "reset_verify.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return ok_cn, counts

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--backup", action="store_true")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    t0 = time.time()
    if a.backup: backup()
    if a.reset: reset()
    if a.verify:
        ok, _ = verify()
        if not ok: sys.exit(2)
    print(f"[done] elapsed={time.time()-t0:.1f}s")