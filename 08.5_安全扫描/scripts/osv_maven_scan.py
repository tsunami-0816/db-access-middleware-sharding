#!/usr/bin/env python3
"""第 8.5 步：对 `mvn dependency:tree` 导出的 Maven 依赖做 OSV 漏洞查询。

用法：
    py -3.11 osv_maven_scan.py <maven_dependency_tree.txt> <out_report.json>
只读依赖清单；联网调用 https://api.osv.dev/v1/querybatch（OSV 公开 API）。
"""
import json
import re
import sys
from pathlib import Path

import requests

TREE_LINE = re.compile(r"([\w.\-]+):([\w.\-]+):(?:jar|pom|war):([^:]+):")


def parse_tree(path: Path):
    deps = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = TREE_LINE.search(line)
        if not m:
            continue
        g, a, v = m.groups()
        if (g, a) == ("com.dbam", "dbam-app"):
            continue
        deps[(g, a, v)] = {"group": g, "artifact": a, "version": v}
    return sorted(deps.values(), key=lambda d: (d["group"], d["artifact"], d["version"]))


def main():
    if len(sys.argv) != 3:
        print("usage: osv_maven_scan.py <tree.txt> <report.json>")
        return 2
    tree_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2])
    deps = parse_tree(tree_path)
    queries = [{"package": {"ecosystem": "Maven", "name": f"{d['group']}:{d['artifact']}"}, "version": d["version"]} for d in deps]
    resp = requests.post(
        "https://api.osv.dev/v1/querybatch",
        json={"queries": queries},
        timeout=60,
    )
    resp.raise_for_status()
    payload = resp.json()
    results = payload.get("results", [])
    findings = []
    for dep, res in zip(deps, results):
        for vuln in res.get("vulns", []) or []:
            findings.append({
                "package": f"{dep['group']}:{dep['artifact']}",
                "version": dep["version"],
                "id": vuln.get("id"),
                "aliases": vuln.get("aliases", []),
                "summary": vuln.get("summary", ""),
                "severity": vuln.get("severity", []),
                "database_specific": vuln.get("database_specific", {}),
                "modified": vuln.get("modified"),
            })
    report = {
        "source": "OSV querybatch (https://api.osv.dev/v1/querybatch)",
        "ecosystem": "Maven",
        "dependency_count": len(deps),
        "dependencies": deps,
        "vuln_count": len(findings),
        "findings": findings,
    }
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"dependency_count": len(deps), "vuln_count": len(findings)}, ensure_ascii=False))
    for f in findings:
        print(f"{f['id']} | {f['package']}:{f['version']} | {f['summary'][:120]}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())