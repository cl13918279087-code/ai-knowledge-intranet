#!/usr/bin/env python3
"""ai-knowledge-base 静态审计扫描器（只读，不改动目标仓库）。"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", "logs"}

def walk():
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            p = Path(root) / f
            yield p

files = list(walk())
by_ext = Counter(p.suffix.lower() for p in files)

py_files = [p for p in files if p.suffix == ".py"]

def read_text(p):
    try:
        return p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None

# 1. 编码问题
non_utf8, bom, crlf = [], [], []
for p in files:
    if p.suffix.lower() not in {".py", ".md", ".json", ".yml", ".yaml", ".txt", ".sh", ".html", ".js", ".css", ".conf"}:
        continue
    b = p.read_bytes()
    if b.startswith(b"\xef\xbb\xbf"):
        bom.append(str(p.relative_to(REPO)))
    if b"\r\n" in b:
        crlf.append(str(p.relative_to(REPO)))
    if read_text(p) is None:
        non_utf8.append(str(p.relative_to(REPO)))

# 2. 硬编码路径与平台绑定
PATTERNS = {
    "abs_user_path": re.compile(r"/Users/[A-Za-z0-9_.-]+"),
    "abs_homebrew": re.compile(r"/opt/homebrew"),
    "abs_tmp": re.compile(r"[\"']/tmp/"),
    "drive_letter": re.compile(r"[\"'][A-Za-z]:[\\\\/]"),
    "launchd": re.compile(r"launchctl|LaunchAgents|\.plist"),
    "windows_only": re.compile(r"winreg|win32api|msvcrt"),
    "posix_only": re.compile(r"os\.fork\(|pwd\.getpwuid|grp\.getgrgid"),
    "shell_true": re.compile(r"shell\s*=\s*True"),
    "os_system": re.compile(r"os\.system\("),
    "tmp_literal": re.compile(r"/tmp\b"),
}
hits = defaultdict(list)
for p in py_files + [x for x in files if x.suffix in {".sh", ".yml", ".yaml", ".conf", ".plist"}]:
    t = read_text(p)
    if t is None:
        continue
    for name, rx in PATTERNS.items():
        for i, line in enumerate(t.splitlines(), 1):
            if rx.search(line):
                hits[name].append(f"{p.relative_to(REPO)}:{i}: {line.strip()[:160]}")

# 3. 文本读写未指定编码
bare_open = []
for p in py_files:
    t = read_text(p) or ""
    for i, line in enumerate(t.splitlines(), 1):
        if re.search(r"\bopen\(", line) and "encoding=" not in line and '"rb"' not in line and "'rb'" not in line:
            bare_open.append(f"{p.relative_to(REPO)}:{i}: {line.strip()[:140]}")
        if re.search(r"\.(read_text|write_text)\(\)", line):
            bare_open.append(f"{p.relative_to(REPO)}:{i}: {line.strip()[:140]}")

# 4. 依赖
imports = set()
for p in py_files:
    t = read_text(p) or ""
    for m in re.finditer(r"^\s*(?:from|import)\s+([A-Za-z0-9_]+)", t, re.M):
        imports.add(m.group(1))
stdlib = set(sys.stdlib_module_names)
third_party = sorted(i for i in imports if i not in stdlib and i not in {"src", "config", "schemas", "routers", "services", "middleware", "auth", "errors", "permissions", "model_cache", "vectorizer", "rag_retriever", "paths", "channels", "content_gen", "api_server"})
req_path = REPO / "requirements.txt"
reqs = []
if req_path.exists():
    for line in req_path.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        name = re.split(r"[<>=!\[;]", line)[0].strip().lower().replace("_", "-")
        reqs.append(name)
declared = {r.replace("_", "-") for r in reqs}
missing_in_req = [m for m in third_party if m.lower().replace("_", "-") not in declared]

# 5. 端点与安全
endpoints = []
for p in py_files:
    t = read_text(p) or ""
    for m in re.finditer(r"@(?:router|app)\.(get|post|put|delete|patch)\(\s*[\"']([^\"']+)", t):
        endpoints.append(f"{m.group(1).upper()} {m.group(2)}")

SECRET_RX = re.compile(r"(?i)(secret|token|password|passwd|api_?key|corp_?id)\s*[=:]\s*[\"'][^\"']{6,}")
secret_hits = []
for p in files:
    if p.suffix.lower() not in {".py", ".json", ".yml", ".yaml", ".env", ".sh", ".md"}:
        continue
    t = read_text(p)
    if not t:
        continue
    for i, line in enumerate(t.splitlines(), 1):
        if SECRET_RX.search(line) and "YOUR_" not in line and "os.environ" not in line and "getenv" not in line:
            secret_hits.append(f"{p.relative_to(REPO)}:{i}: {line.strip()[:120]}")

# 6. 代码规模
loc = 0
for p in py_files:
    t = read_text(p)
    if t:
        loc += len([l for l in t.splitlines() if l.strip() and not l.strip().startswith("#")])

# 7. 测试与 CI
tests = [p for p in py_files if p.name.startswith("test_") or "tests" in p.parts]
ci = [str(p.relative_to(REPO)) for p in files if ".github/workflows" in str(p)]

# 8. 危险调用
danger = defaultdict(list)
for p in py_files:
    t = read_text(p) or ""
    for i, line in enumerate(t.splitlines(), 1):
        for key, rx in {
            "eval_exec": re.compile(r"\b(eval|exec)\("),
            "pickle": re.compile(r"pickle\.load"),
            "yaml_load": re.compile(r"yaml\.load\((?!.*Loader)"),
            "verify_false": re.compile(r"verify\s*=\s*False"),
            "cors_star": re.compile(r"allow_origins\s*=\s*\[\s*[\"']\*"),
            "debug_true": re.compile(r"debug\s*=\s*True"),
        }.items():
            if rx.search(line):
                danger[key].append(f"{p.relative_to(REPO)}:{i}: {line.strip()[:120]}")

result = {
    "repo": str(REPO),
    "commit": os.popen(f"git -C {REPO} rev-parse --short HEAD").read().strip(),
    "file_count": len(files),
    "by_ext": dict(by_ext.most_common(12)),
    "py_files": len(py_files),
    "py_loc": loc,
    "non_utf8": non_utf8,
    "bom": bom,
    "crlf_count": len(crlf),
    "crlf_sample": crlf[:8],
    "hits": {k: v for k, v in hits.items()},
    "bare_open_count": len(bare_open),
    "bare_open_sample": bare_open[:25],
    "third_party_imports": third_party,
    "declared_requirements": reqs,
    "missing_in_requirements": missing_in_req,
    "endpoints_count": len(endpoints),
    "endpoints": endpoints,
    "secret_hits": secret_hits,
    "danger": dict(danger),
    "tests_count": len(tests),
    "ci": ci,
    "has_dockerignore": (REPO / ".dockerignore").exists(),
    "has_env": (REPO / ".env").exists(),
    "has_license": any((REPO / n).exists() for n in ["LICENSE", "LICENSE.md", "LICENSE.txt"]),
}

OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({k: (v if not isinstance(v, list) else len(v)) for k, v in result.items()}, ensure_ascii=False, indent=2))
