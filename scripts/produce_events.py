#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""produce_events.py — 生产订单事件到 Kafka topic order_events（T-17 / T-21 / D-40）。

用法：
  py -3.11 scripts/produce_events.py --count 100 --dup 5 --bad 2 --run-id r1
  py -3.11 scripts/produce_events.py --count 10000 --dup 100 --bad 5   # pipeline_drill 调用
事件 schema（D-40）：{"eventId","userId","orderNo","amount","status","sku","qty","createdAt"}
 - userId = (i % 4) + 4 * (200000 + i // 4)  → 4 片均匀（user_id % 4 = i % 4）
 - --dup N ：把前 N 条再发一遍（相同 eventId → 消费端 duplicateSkipped）
 - --bad N ：发 N 条坏事件（N 条里交替为缺字段 JSON / 非 JSON 文本 → 3 次重试后进 DLT）
实现：直接调 java 主类 kafka.tools.ConsoleProducer + 通配符 classpath（...\libs\* 由 JVM 展开），通过 stdin 喂 JSON 行，
不依赖第三方 kafka 客户端库，也不走 bin\windows\*.bat（Q-011：bat 会把 122 个 jar 全路径拼进 -cp 超 cmd 8191 上限 → 必报
“The input line is too long”；与 kafka-start.py 同口径）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
# 5.5 评审 P2-6：与 kafka-start.py 同口径取 Kafka 解压目录（项目路径 >48 字符时 kafka-start 会解压到盘根 D:\dbam-kafka，
# 旧实现写死 PROJ/_tmp/kafka → 干净环境下找不到 console producer）；可用环境变量 DBAM_KAFKA_DIR 覆盖。
_DEFAULT_TMP = PROJ / "_tmp" / "kafka"
KAFKA_TMP = Path(os.environ["DBAM_KAFKA_DIR"]) if os.environ.get("DBAM_KAFKA_DIR") else (
    _DEFAULT_TMP if len(str(_DEFAULT_TMP)) <= 48 else Path(PROJ.anchor) / "dbam-kafka"
)
KAFKA_HOME = KAFKA_TMP / "kafka_2.13-3.8.0"
PRODUCER = KAFKA_HOME / "bin" / "windows" / "kafka-console-producer.bat"
BOOTSTRAP = "127.0.0.1:9092"
JAVA_HOME = os.environ.get("JAVA_HOME") or r"D:\java\jdk-17"
JAVA = str(Path(JAVA_HOME) / "bin" / "java.exe")
JAVA_CP = str(KAFKA_HOME / "libs" / "*")
PRODUCER_MAIN = "kafka.tools.ConsoleProducer"
LOG4J_OPT = "-Dlog4j.configuration=file:" + str(KAFKA_HOME / "config" / "tools-log4j.properties").replace("\\", "/")
STATUS = ["CREATED", "PAID", "SENT", "DONE"]


def build_events(run_id: str, count: int, dup: int, bad: int) -> list[str]:
    lines: list[str] = []
    base: list[str] = []
    for i in range(count):
        evt = {
            "eventId": f"evt-{run_id}-{i:06d}",
            "userId": (i % 4) + 4 * (200000 + i // 4),
            "orderNo": f"ORD-{run_id}-{i:06d}",
            "amount": round(50 + (i % 500) + 0.5, 2),
            "status": STATUS[i % 4],
            "sku": f"SKU-{i % 10}",
            "qty": 1 + i % 3,
            "createdAt": "2026-12-26T04:00:00",
        }
        s = json.dumps(evt, ensure_ascii=False, separators=(",", ":"))
        base.append(s)
    lines.extend(base)
    for i in range(min(dup, count)):
        lines.append(base[i])  # 重复 eventId → duplicateSkipped
    for i in range(bad):
        if i % 2 == 0:
            lines.append(json.dumps({"eventId": f"bad-{run_id}-{i:03d}", "userId": 1}, ensure_ascii=False))
        else:
            lines.append(f"not-a-json-{run_id}-{i:03d}")
    return lines


def send(lines: list[str], topic: str, timeout: int = 300) -> int:
    if not Path(JAVA).exists():
        print(f"[produce_events] 找不到 {JAVA}，请设置 JAVA_HOME（默认 D:\\java\\jdk-17）")
        return 1
    if not (KAFKA_HOME / "libs").exists():
        print(f"[produce_events] 找不到 Kafka libs：{KAFKA_HOME / 'libs'}，先跑 py -3.11 scripts/kafka-start.py start")
        return 1
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    # Q-011 修复：直调 java 主类 + 通配符 classpath（不经 cmd，无 8191 字符上限）
    cmd = [JAVA, "-Xmx256m", LOG4J_OPT, "-cp", JAVA_CP, PRODUCER_MAIN,
           "--bootstrap-server", BOOTSTRAP, "--topic", topic]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, input=payload, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f"[produce_events] 发送超时（>{timeout}s），已发条数未知")
        return 1
    err = (p.stderr or b"").decode("utf-8", "replace")
    if p.returncode != 0:
        print(f"[produce_events] 发送失败 rc={p.returncode}: {err[-400:]}")
        return 1
    print(f"[produce_events] 已发送 {len(lines)} 条到 {topic}（{time.time() - t0:.1f}s）")
    return 0


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description="dbam produce_events")
    ap.add_argument("--count", type=int, default=100, help="正常事件条数")
    ap.add_argument("--dup", type=int, default=0, help="重复 eventId 条数")
    ap.add_argument("--bad", type=int, default=0, help="坏事件条数（进 DLT）")
    ap.add_argument("--run-id", default="", help="本次运行标识（默认时间戳）")
    ap.add_argument("--topic", default="order_events")
    ap.add_argument("--dry-run", action="store_true", help="只打印条数不发")
    args = ap.parse_args()
    run_id = args.run_id or time.strftime("%H%M%S")
    lines = build_events(run_id, args.count, args.dup, args.bad)
    print(f"[produce_events] run_id={run_id} 计划发送 total={len(lines)}（正常 {args.count} + 重复 {min(args.dup, args.count)} + 坏 {args.bad}）")
    if args.dry_run:
        print(lines[0])
        return 0
    rc = send(lines, args.topic)
    print(f"[produce_events] run_id={run_id} produced={len(lines)}" if rc == 0 else "[produce_events] failed")
    return rc


if __name__ == "__main__":
    sys.exit(main())