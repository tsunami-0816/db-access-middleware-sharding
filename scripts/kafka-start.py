#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""kafka-start.py — 本机 KRaft 单节点 Kafka 3.8.0 启停（T-01 / L5 数据管道用，端口 9092 / 9093）。

用法：
  py -3.11 scripts/kafka-start.py start | stop | status
依赖：_tmp/kafka/kafka_2.13-3.8.0.tgz（已下载）→ 解压到 _tmp/kafka/kafka_2.13-3.8.0；
      JAVA_HOME（默认 D:\\java\\jdk-17）；日志 _tmp/kafka/kafka.log；pid _tmp/kafka/kafka.pid。
说明：单节点 KRaft（broker+controller 同进程），log.dirs=_tmp/kafka/data；启动后自动建 topic order_events(1 分区) 与 order_events.DLT。
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import uuid
from pathlib import Path

PROJ = Path(__file__).resolve().parent.parent
_DEFAULT_TMP = PROJ / "_tmp" / "kafka"
# Windows 的 cmd 单条命令行上限 8191 字符，而 kafka-run-class.bat / kafka-storage.bat 会把 libs 下 100+ 个 jar 的
# 全路径拼进 -cp；项目在中文长路径（D:\lg\project\工作流测试\projects\db-access-middleware-sharding）时必炸
# “The input line is too long” → 临时目录过长就换到盘根短目录（D:\dbam-kafka），也可用环境变量 DBAM_KAFKA_DIR 指定。
KAFKA_TMP = Path(os.environ["DBAM_KAFKA_DIR"]) if os.environ.get("DBAM_KAFKA_DIR") else (
    _DEFAULT_TMP if len(str(_DEFAULT_TMP)) <= 48 else Path(PROJ.anchor) / "dbam-kafka"
)
TGZ_NAMES = ("kafka_2.13-3.8.0.tgz",)
HOME = KAFKA_TMP / "kafka_2.13-3.8.0"
WIN_BIN = HOME / "bin" / "windows"
DATA = KAFKA_TMP / "data"
CONF = KAFKA_TMP / "kraft-server.properties"
LOG = KAFKA_TMP / "kafka.log"
PID = KAFKA_TMP / "kafka.pid"
BOOTSTRAP = "127.0.0.1:9092"
JAVA_HOME = os.environ.get("JAVA_HOME") or r"D:\java\jdk-17"
TOPICS = [("order_events", 1), ("order_events.DLT", 1)]
# 2026-12-26 夜间 50 轮：不走 bin\windows\kafka-*.bat —— kafka-run-class.bat 会把 libs 下 122 个 jar 全路径拼进
# -cp（实测 7858 字符）+ java 路径/参数 → 超过 cmd 8191 字符上限，报“The input line is too long”直接 rc=255。
# 改为直接调 java 主类 + 通配符 classpath（...\libs\* 由 JVM 自行展开），彻底绕开 bat。
JAVA = str(Path(JAVA_HOME) / "bin" / "java.exe")
CP = str(HOME / "libs" / "*")
LOG4J_OPT = "-Dlog4j.configuration=file:" + str(HOME / "config" / "tools-log4j.properties").replace("\\", "/")


def java_cmd(main_class: str, *args: str, heap: tuple = ("-Xmx256m",)) -> list:
    return [JAVA, *heap, LOG4J_OPT, "-cp", CP, main_class, *args]


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0):
            return True
    except OSError:
        return False


def k_env() -> dict:
    env = dict(os.environ)
    env["JAVA_HOME"] = JAVA_HOME
    env["KAFKA_HEAP_OPTS"] = "-Xmx256m -Xms128m"
    return env


def run(cmd, timeout=120):
    p = subprocess.run(cmd, env=k_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def find_tgz() -> Path | None:
    for base in (KAFKA_TMP, _DEFAULT_TMP, PROJ / "_tmp" / "kafka"):
        for n in TGZ_NAMES:
            if (base / n).exists():
                return base / n
    return None


def ensure_unpacked() -> bool:
    if (WIN_BIN / "kafka-server-start.bat").exists():
        return True
    tgz = find_tgz()
    if tgz is None:
        print(f"[kafka] 缺少安装包 kafka_2.13-3.8.0.tgz（可下载 https://archive.apache.org/dist/kafka/3.8.0/kafka_2.13-3.8.0.tgz）")
        return False
    KAFKA_TMP.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tgz, "r:gz") as tf:
        tf.extractall(KAFKA_TMP)
    return (WIN_BIN / "kafka-server-start.bat").exists()


def write_conf():
    DATA.mkdir(parents=True, exist_ok=True)
    log_dirs = str(DATA).replace("\\", "/")
    CONF.write_text(
        "process.roles=broker,controller\n"
        "node.id=1\n"
        "controller.quorum.voters=1@127.0.0.1:9093\n"
        "listeners=PLAINTEXT://127.0.0.1:9092,CONTROLLER://127.0.0.1:9093\n"
        "advertised.listeners=PLAINTEXT://127.0.0.1:9092\n"
        "controller.listener.names=CONTROLLER\n"
        "listener.security.protocol.map=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT\n"
        "inter.broker.listener.name=PLAINTEXT\n"
        f"log.dirs={log_dirs}\n"
        "num.partitions=1\n"
        "offsets.topic.replication.factor=1\n"
        "transaction.state.log.replication.factor=1\n"
        "transaction.state.log.min.isr=1\n"
        "group.initial.rebalance.delay.ms=0\n"
        "auto.create.topics.enable=true\n"
        "log.retention.hours=24\n",
        encoding="utf-8",
    )


def fmt_storage() -> int:
    meta = DATA / "meta.properties"
    if meta.exists():
        return 0
    rc, out = run(java_cmd("kafka.tools.StorageTool", "random-uuid"))
    cid = ""
    for ln in reversed(out.strip().splitlines()):
        s = ln.strip()
        if s and len(s) <= 64 and " " not in s and "=" not in s:
            cid = s
            break
    if not cid:
        cid = str(uuid.uuid4()).replace("-", "")
    print(f"[kafka] cluster id = {cid}")
    rc, out = run(java_cmd("kafka.tools.StorageTool", "format", "-t", cid, "-c", str(CONF)))
    print(f"[kafka] storage format rc={rc}: {out.strip()[-200:]}")
    return rc


def create_topics():
    for topic, parts in TOPICS:
        rc, out = run(java_cmd("org.apache.kafka.tools.TopicCommand", "--bootstrap-server", BOOTSTRAP,
                               "--create", "--if-not-exists", "--topic", topic, "--partitions", str(parts), "--replication-factor", "1"))
        print(f"[kafka] topic {topic} rc={rc}")
        if rc != 0:
            print(out.strip()[-300:])


def start() -> int:
    if port_open(9092):
        print("[kafka] already running (9092 open)")
        create_topics()
        return 0
    if not ensure_unpacked():
        return 1
    write_conf()
    fmt_storage()
    logf = open(LOG, "ab")
    proc = subprocess.Popen(java_cmd("kafka.Kafka", str(CONF), heap=("-Xmx256m", "-Xms128m")),
                            stdout=logf, stderr=subprocess.STDOUT, env=k_env())
    PID.write_text(str(proc.pid), encoding="utf-8")
    t0 = time.time()
    while time.time() - t0 < 90:
        if port_open(9092):
            print(f"[kafka] UP pid={proc.pid} elapsed={int(time.time() - t0)}s")
            create_topics()
            return 0
        if proc.poll() is not None:
            print(f"[kafka] 进程提前退出 rc={proc.returncode}，见 {LOG}")
            return 1
        time.sleep(2)
    print("[kafka] 启动超时，见 " + str(LOG))
    return 1


def stop() -> int:
    if PID.exists():
        try:
            pid = int(PID.read_text(encoding="utf-8").strip())
            run(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=30)
        except Exception as ex:  # noqa: BLE001
            print("[kafka] stop:", ex)
        PID.unlink(missing_ok=True)
    # 兜底：按端口杀残留 java（仅当 9092 仍开）
    if port_open(9092):
        run(["powershell", "-NoProfile", "-Command",
             "Get-NetTCPConnection -LocalPort 9092 -State Listen -ErrorAction SilentlyContinue | "
             "ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"], timeout=30)
    print("[kafka] stopped")
    return 0


def status() -> int:
    ok = port_open(9092)
    print(f"[kafka] {'running' if ok else 'stopped'} (127.0.0.1:9092)")
    return 0 if ok else 1


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    if len(sys.argv) < 2 or sys.argv[1] not in ("start", "stop", "status"):
        print("用法: py -3.11 scripts/kafka-start.py start|stop|status")
        return 2
    return {"start": start, "stop": stop, "status": status}[sys.argv[1]]()


if __name__ == "__main__":
    sys.exit(main())