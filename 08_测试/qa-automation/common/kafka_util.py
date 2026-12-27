#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""Kafka 事件生产辅助：调用项目既有 produce_events.py（不重写生产逻辑）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def produce_events(project_root: Path, count: int, dup: int = 0, bad: int = 0,
                   run_id: str = "", timeout: int = 180) -> subprocess.CompletedProcess:
    script = project_root / "scripts" / "produce_events.py"
    cmd = [sys.executable, str(script), "--count", str(count), "--dup", str(dup), "--bad", str(bad)]
    if run_id:
        cmd += ["--run-id", run_id]
    return subprocess.run(cmd, cwd=str(project_root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)