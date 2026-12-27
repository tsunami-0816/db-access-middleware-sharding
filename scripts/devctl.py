#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""devctl.py — 一键启停 / 状态 / 日志（D-57 / D-59 / T-01 / T-27 / C25）。

用法：
  py -3.11 scripts/devctl.py up        # 起 7 组件：mysql_m0/m1/s0/s1 + redis + kafka + app
  py -3.11 scripts/devctl.py down      # 停 app + kafka + docker compose stop（不动数据卷）
  py -3.11 scripts/devctl.py status    # 组件状态表
  py -3.11 scripts/devctl.py logs      # 看后端日志尾部
说明：
  - docker compose 只 stop，不 down -v（数据卷保留；清数据属删数据操作需用户确认）。
  - app = java -Xmx256m -jar 05_代码/backend/target/dbam-app.jar；环境变量来自 05_代码/.env。
  - kafka 由 scripts/kafka-start.py 管理（KRaft 单节点，端口 9092/9093）。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROJ = Path(__file__).resolve().parent.parent
CODE = PROJ / "05_代码"
BACKEND = CODE / "backend"
LOGDIR = CODE / "logs"
ENV_FILE = CODE / ".env"
PID_FILE = LOGDIR / "app.pid"
JAR = BACKEND / "target" / "dbam-app.jar"
KAFKA_SCRIPT = PROJ / "scripts" / "kafka-start.py"
APP_PORT = 8099
BASE = f"http://127.0.0.1:{APP_PORT}"
JAVA_HOME = os.environ.get("JAVA_HOME") or r"D:\java\jdk-17"
JAVA = str(Path(JAVA_HOME) / "bin" / "java.exe")
MVN = r"D:\Maven\apache-maven-3.9.16\bin\mvn.cmd"

SERVICES = ["mysql-m0", "mysql-m1", "mysql-s0", "mysql-s1", "redis"]


def load_env() -> dict:
    env = dict(os.environ)
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    env.setdefault("JAVA_HOME", JAVA_HOME)
    return env


def run(cmd, cwd=None, env=None, timeout=None):
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, timeout=timeout, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as ex:  # noqa: BLE001
        return 1, f"{type(ex).__name__}: {ex}"


def compose(args, env, timeout=180):
    cmd = ["docker", "compose", "--env-file", str(ENV_FILE), *args]
    return run(cmd, cwd=str(CODE), env=env, timeout=timeout)


def http_get(url, timeout=3):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except Exception as ex:  # noqa: BLE001
        return None, str(ex)


def port_open(port, host="127.0.0.1", timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def docker_status() -> dict:
    rc, out = run(["docker", "compose", "--env-file", str(ENV_FILE), "ps", "--format", "json"], cwd=str(CODE), timeout=30)
    res = {}
    if rc != 0:
        return res
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            j = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        svc = j.get("Service") or j.get("Name")
        res[svc] = {
            "state": (j.get("State") or "").lower(),
            "health": (j.get("Health") or "").lower(),
            "name": j.get("Name"),
        }
    return res


def wait_containers(env, timeout=120) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = docker_status()
        ok = True
        for svc in SERVICES:
            info = st.get(svc)
            if not info or info["state"] != "running":
                ok = False
                break
            if info["health"] and info["health"] != "healthy":
                ok = False
                break
        if ok:
            return True
        time.sleep(2)
    return False


def kafka_call(action: str):
    if not KAFKA_SCRIPT.exists():
        return 1, "kafka-start.py 不存在"
    return run([sys.executable, str(KAFKA_SCRIPT), action], cwd=str(PROJ), timeout=180)


def app_health(timeout=3):
    code, body = http_get(f"{BASE}/actuator/health", timeout=timeout)
    return code == 200, code, body


def read_pid():
    if not PID_FILE.exists():
        return None
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except Exception:  # noqa: BLE001
        return None


def pid_alive(pid) -> bool:
    if not pid:
        return False
    rc, out = run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], timeout=15)
    return rc == 0 and str(pid) in out


def start_app(env, build=True, timeout=150) -> bool:
    ok, _, _ = app_health()
    if ok:
        print("[app] already UP")
        return True
    LOGDIR.mkdir(parents=True, exist_ok=True)
    if build and not JAR.exists():
        print("[app] jar 不存在，离线打包 mvn -o -q package -DskipTests ...")
        menv = dict(env)
        menv["MAVEN_OPTS"] = "-Xmx320m -XX:+UseSerialGC"
        rc, out = run([MVN, "-o", "-B", "-q", "package", "-DskipTests"], cwd=str(BACKEND), env=menv, timeout=300)
        if rc != 0:
            print("[app] 打包失败：\n" + out[-1500:])
            return False
    if not JAR.exists():
        print("[app] 缺少 " + str(JAR))
        return False
    logf = open(LOGDIR / "app.log", "ab")
    cmd = [JAVA, "-Xmx256m", "-XX:+UseSerialGC", "-Dfile.encoding=UTF-8", "-jar", str(JAR)]
    proc = subprocess.Popen(cmd, cwd=str(BACKEND), env=env, stdout=logf, stderr=subprocess.STDOUT)
    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    t0 = time.time()
    while time.time() - t0 < timeout:
        code, _ = http_get(f"{BASE}/api/health", timeout=3)
        if code == 200:
            print(f"[app] UP pid={proc.pid} elapsed={int(time.time() - t0)}s")
            return True
        if proc.poll() is not None:
            print(f"[app] 进程提前退出 rc={proc.returncode}，见 {LOGDIR / 'app.log'}")
            return False
        time.sleep(2)
    print("[app] 启动超时")
    return False


def stop_app():
    pid = read_pid()
    if pid and pid_alive(pid):
        run(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=20)
        print(f"[app] stopped pid={pid}")
    else:
        print("[app] not running")
    try:
        PID_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def cmd_up(args):
    t0 = time.time()
    env = load_env()
    rc, out = compose(["up", "-d"], env)
    print(f"[compose up -d] rc={rc}")
    ok_cont = wait_containers(env, timeout=120)
    print(f"[docker] containers healthy={ok_cont}")
    rc_k, out_k = kafka_call("start")
    print(f"[kafka] rc={rc_k} {out_k.strip()[-200:]}")
    ok_app = start_app(env, build=not args.no_build)
    ok_kafka = port_open(9092)
    comps = {
        "mysql_m0": ok_cont, "mysql_m1": ok_cont, "mysql_s0": ok_cont, "mysql_s1": ok_cont,
        "redis": ok_cont, "kafka": ok_kafka, "app": ok_app,
    }
    print("\n=== devctl up 汇总 ===")
    for k, v in comps.items():
        print(f"  {k:<10} {'UP' if v else 'DOWN'}")
    up_cnt = sum(1 for v in comps.values() if v)
    print(f"组件 {up_cnt}/7 UP，耗时 {int(time.time() - t0)}s")
    return 0 if up_cnt == 7 else 1


def cmd_down(args):
    stop_app()
    rc, out = kafka_call("stop")
    print(f"[kafka] stop rc={rc}")
    env = load_env()
    rc, out = compose(["stop"], env)
    print(f"[compose stop] rc={rc}（数据卷保留）")
    return 0


def cmd_status(args):
    env = load_env()
    st = docker_status()
    print("=== 组件状态 ===")
    for svc in SERVICES:
        info = st.get(svc, {})
        print(f"  {svc:<10} {info.get('state', 'missing') or 'missing':<10} health={info.get('health', '-')}")
    print(f"  kafka       {'running' if port_open(9092) else 'stopped'}")
    ok, code, _ = app_health()
    print(f"  app         {'UP' if ok else 'DOWN'} (http {code})")
    return 0


def cmd_logs(args):
    log = LOGDIR / "app.log"
    if not log.exists():
        print("暂无 app.log")
        return 0
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    print("\n".join(lines[-args.tail:]))
    return 0


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description="dbam devctl")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_up = sub.add_parser("up")
    p_up.add_argument("--no-build", action="store_true")
    p_up.set_defaults(func=cmd_up)
    sub.add_parser("down").set_defaults(func=cmd_down)
    sub.add_parser("status").set_defaults(func=cmd_status)
    p_logs = sub.add_parser("logs")
    p_logs.add_argument("--tail", type=int, default=60)
    p_logs.set_defaults(func=cmd_logs)
    args = ap.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()