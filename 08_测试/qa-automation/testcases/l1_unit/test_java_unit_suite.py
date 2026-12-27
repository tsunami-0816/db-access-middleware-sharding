#!/usr/bin/env python3.11
# -*- coding: utf-8 -*-
"""L1：调度项目既有 Java JUnit 单测套件（pytest 四层框架的 L1 入口）。"""
from __future__ import annotations

import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[4]
BACKEND_DIR = PROJECT_ROOT / "05_代码" / "backend"
SUREFIRE_DIR = BACKEND_DIR / "target" / "surefire-reports"
EVIDENCE_DIR = PROJECT_ROOT / "08_测试" / "evidence"


@pytest.mark.l1
@pytest.mark.p0
def test_java_unit_suite_all_green():
    """运行 mvn -o -B test，断言失败/错误=0、自动化用例数≥40、方言单测≥20。"""
    mvn = shutil.which("mvn")
    if not mvn:
        pytest.skip("本机无 mvn，无法执行 L1 Java 单元测试")

    env = dict(os.environ)
    env.setdefault("MAVEN_OPTS", "-Xmx512m")
    proc = subprocess.run(
        [mvn, "-o", "-B", "test"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=420,
    )
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / "pytest_l1_mvn_test.log").write_text(
        proc.stdout + "\n--- STDERR ---\n" + proc.stderr, encoding="utf-8"
    )

    assert proc.returncode == 0, f"Maven test 失败 rc={proc.returncode}，见 pytest_l1_mvn_test.log"

    reports = sorted(SUREFIRE_DIR.glob("TEST-*.xml"))
    assert reports, "未找到 surefire 报告，Maven test 可能未真正执行"

    total = failures = errors = skipped = 0
    suites: dict[str, int] = {}
    for path in reports:
        root = ET.parse(path).getroot()
        suite = root.attrib
        suites[suite.get("name", path.stem)] = int(suite.get("tests", 0))
        total += int(suite.get("tests", 0))
        failures += int(suite.get("failures", 0))
        errors += int(suite.get("errors", 0))
        skipped += int(suite.get("skipped", 0))

    dialect_tests = sum(v for k, v in suites.items() if "DialectAdapterTest" in k)
    assert failures == 0 and errors == 0, f"JUnit 存在 failures={failures} errors={errors}"
    assert skipped == 0, f"JUnit 存在 skipped={skipped}"
    assert total >= 40, f"JUnit 自动化用例仅 {total} 条，低于 40"
    assert dialect_tests >= 20, f"方言单测仅 {dialect_tests} 条，低于 20"

    summary = {
        "total": total,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "dialectAdapterTests": dialect_tests,
        "suites": suites,
    }
    import json

    (EVIDENCE_DIR / "l1_junit_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )