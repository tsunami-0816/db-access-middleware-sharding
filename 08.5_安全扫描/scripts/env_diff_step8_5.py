#!/usr/bin/env python3
"""第 8.5 步：代码环境变量引用 vs .env.example.template 差集（SOP §2.13 五项动作 ③）。

用法：py -3.11 env_diff_step8_5.py <project_root> <out_txt>
扫描 application.yml / docker-compose.yml / scripts/*.py 中的环境变量引用，
与 05_代码/.env.example.template 声明的 key 比对。
"""
import re
import sys
from pathlib import Path

REF_YML = re.compile(r"\$\{([A-Z][A-Z0-9_]+)(?::[^}]*)?\}")
REF_PY = re.compile(r"os\.environ(?:\.get\(|\[)\s*[\"']([A-Z][A-Z0-9_]+)[\"']")


def main():
    root = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    code = root / "05_代码"
    tpl = code / ".env.example.template"
    declared = set()
    for line in tpl.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            declared.add(s.split("=", 1)[0].strip())
    refs = {}
    for rel in ["backend/src/main/resources/application.yml", "docker-compose.yml"]:
        p = code / rel
        if p.exists():
            for m in REF_YML.finditer(p.read_text(encoding="utf-8", errors="replace")):
                refs.setdefault(m.group(1), []).append(rel)
    for p in sorted((root / "scripts").glob("*.py")):
        for m in REF_PY.finditer(p.read_text(encoding="utf-8", errors="replace")):
            refs.setdefault(m.group(1), []).append("scripts/" + p.name)
    missing = sorted(k for k in refs if k not in declared)
    extra = sorted(declared - set(refs))
    lines = [
        f"declared={len(declared)} referenced={len(refs)} missing={len(missing)} extra={len(extra)}",
        "referenced keys:",
    ]
    for k in sorted(refs):
        lines.append(f"  {k}: {', '.join(sorted(set(refs[k])))}")
    lines.append("missing (代码引用但 .env.example.template 缺失): " + (", ".join(missing) if missing else "无"))
    lines.append("extra (.env.example.template 有但未被上述扫描引用): " + (", ".join(extra) if extra else "无"))
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:3]))
    print("missing:", missing)
    print("extra:", extra)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())