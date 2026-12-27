#!/usr/bin/env python3
"""第 8.5 步：补全 OSV 漏洞详情（严重级别/摘要/修复版本），供人工分级。

用法：
    py -3.11 osv_maven_details.py <osv_maven_report.json> <out_details.json>
只读公开 OSV API。
"""
import concurrent.futures as cf
import json
import sys
from pathlib import Path

import requests


def fetch(vid: str):
    r = requests.get(f"https://api.osv.dev/v1/vulns/{vid}", timeout=30)
    r.raise_for_status()
    return vid, r.json()


def main():
    if len(sys.argv) != 3:
        print("usage: osv_maven_details.py <report.json> <details.json>")
        return 2
    report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    ids = sorted({f["id"] for f in report.get("findings", [])})
    details = {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for vid, body in ex.map(fetch, ids):
            details[vid] = body
    Path(sys.argv[2]).write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding="utf-8")
    counts = {}
    for vid, body in details.items():
        sev = (body.get("database_specific") or {}).get("severity") or "UNKNOWN"
        counts[sev] = counts.get(sev, 0) + 1
    print(json.dumps({"detail_count": len(details), "severity": counts}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())