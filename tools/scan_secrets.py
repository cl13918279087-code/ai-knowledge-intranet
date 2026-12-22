#!/usr/bin/env python3
"""敏感信息扫描（整改第 38 项）。

两类扫描：
1. 工作树：遍历受版本控制的文件，按模式匹配凭据、密钥、内网地址。
2. 历史：`git log -p` 全量修补文本同样匹配 —— 历史里的密钥即使已删除，
   仍然可以从旧提交里取出来用，这一点必须单独核。

命中不一定都是真问题（示例配置、文档里的占位符很常见），
所以每条命中都要么修掉，要么写进 `.secrets-allowlist` 并说明理由。

用法：
    python tools/scan_secrets.py                 # 工作树 + 历史
    python tools/scan_secrets.py --tree          # 只扫工作树
    python tools/scan_secrets.py --history       # 只扫历史
    python tools/scan_secrets.py --root <目录>   # 扫别的仓库（回归测试用）
退出码 0 = 无未豁免命中，1 = 有命中。

`--root` 是给测试用的：扫描规则的误报会让人往 allowlist 里堆垃圾，漏报会直接
放走密钥。两种错都得能反证，而反证不可能拿真实仓库做样本。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ALLOWLIST = REPO / ".secrets-allowlist"

# 刻意写得宽，误报靠 allowlist 收口：漏报的代价远高于误报。
PATTERNS = [
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("slack_token", re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("generic_secret", re.compile(r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|password)\b\s*[:=]\s*['\"][^'\"\s]{8,}['\"]")),
    ("jwt_literal", re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("private_ip", re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")),
    ("internal_host", re.compile(r"\b[\w.-]+\.(?:internal|intranet|corp|local)\b")),
    ("db_dsn", re.compile(r"(?i)\b(?:mysql|postgres|postgresql|mongodb|redis)://[^\s:'\"]+:[^\s@'\"]+@")),
]

# 明显是占位符或测试值的片段，直接跳过，不占用 allowlist。
SAFE_MARKERS = (
    "example.com", "localhost", "127.0.0.1", "0.0.0.0", "test-secret",
    "<your", "xxx", "changeme", "placeholder", "dummy", "fake",
)

SKIP_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".gz",
    ".mp3", ".mp4", ".wav", ".pptx", ".docx", ".xlsx", ".woff", ".woff2", ".ttf",
}



def _utf8_stdout() -> None:
    """Windows 控制台默认 cp1252，打印中文/框线字符会抛 UnicodeEncodeError。
    统一改成 UTF-8 并按需替换不可编码字符，避免门禁因编码问题假失败。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

def load_allowlist(allowlist: Path | None = None) -> list[tuple[str, str]]:
    allowlist = allowlist or ALLOWLIST
    entries = []
    if not allowlist.exists():
        return entries
    for raw in allowlist.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("#", 1)
        entries.append((parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""))
    return entries


def is_allowed(path: str, kind: str, lineno: int | str, entries) -> bool:
    for pattern, _reason in entries:
        if pattern in (f"{path}:{lineno}", f"{path}:{kind}", f"{path}", kind):
            return True
    return False


def scan_text(text: str, path: str, lineno_base: int | str, entries, hits: list) -> None:
    for idx, line in enumerate(text.splitlines(), start=1):
        low = line.lower()
        if any(marker in low for marker in SAFE_MARKERS):
            continue
        for kind, rx in PATTERNS:
            if not rx.search(line):
                continue
            lineno = f"{lineno_base}:{idx}" if isinstance(lineno_base, int) else lineno_base
            if is_allowed(path, kind, lineno, entries):
                continue
            hits.append((path, lineno, kind, line.strip()[:140]))


def tree_scan(entries, repo: Path | None = None, allowlist: Path | None = None) -> list:
    repo = repo or REPO
    allowlist = allowlist or ALLOWLIST
    files = subprocess.run(
        ["git", "-C", str(repo), "ls-files"],
        capture_output=True, text=True, check=True,
        encoding="utf-8", errors="replace",
    ).stdout.split()
    hits = []
    for rel in files:
        path = repo / rel
        if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
            continue
        if path.resolve() == allowlist.resolve():
            # 豁免清单本身必然包含被豁免的匹配串，扫它没有意义（会自我命中）
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        scan_text(text, rel, "", entries, hits)
    return hits


_OCTAL = re.compile(r"\\([0-7]{1,3})")
_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def _unquote_git_path(text: str) -> str:
    """解开 git 的 C 风格引号转义（\\346\\225\\264 之类）。

    关键点：git 的八进制转义是**字节**，不是码点。逐字节 chr() 得到的是
    latin-1 乱码（`æ\x95´æ\x94¹`），必须先拼成 bytes 再按 UTF-8 解码。
    即便加了 quotePath=false，含制表符/引号/换行的路径仍会被加引号。
    """
    out = bytearray()
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            m = _OCTAL.match(text, i)
            if m:
                out.append(int(m.group(1), 8) & 0xFF)
                i = m.end()
                continue
            nxt = text[i + 1]
            out.append(_ESCAPES.get(nxt, ord(nxt)))
            i += 2
            continue
        out.extend(ch.encode("utf-8"))
        i += 1
    return out.decode("utf-8", errors="replace")


def parse_diff_path(line: str) -> str:
    """从 `diff --git a/x b/x` 抽出 b 侧路径。

    看起来只是切字符串，但这里曾经把整行当成路径：中文文件名会被 git 加引号，
    `split(" b/")` 切不出来，于是命中记录里的 path 是整行 diff 头，
    豁免清单写什么都匹配不上，只剩"改写历史"一条路。
    """
    rest = line[len("diff --git "):].rstrip()
    if rest.startswith('"'):
        quoted = re.findall(r'"((?:[^"\\]|\\.)*)"', rest)
        cand = _unquote_git_path(quoted[-1]) if quoted else rest
    else:
        cand = rest.split(" b/")[-1]
    if cand.startswith(("a/", "b/")):
        cand = cand[2:]
    return cand


def history_scan(entries, repo: Path | None = None, allowlist: Path | None = None) -> list:
    """逐提交扫新增行。只看 `+` 行，避免同一行被反复计入。"""
    repo = repo or REPO
    allowlist = allowlist or ALLOWLIST
    # git 的输出恒为 UTF-8，不能交给 locale 编码解码：Windows  runner 默认 cp1252，
    # 历史里只要有一行中文就会 UnicodeDecodeError，工具直接崩在解码阶段——
    # 而崩在解码阶段和"扫出命中"长得不一样，很容易被当成工具坏了而不是代码有 bug。
    log = subprocess.run(
        # core.quotePath=false：默认 git 会把非 ASCII 路径转成 "\346\225..." 形式，
        # 那样解析出来的 path 是一整行 diff 头，豁免清单永远匹配不上（2026-12-22 实际踩到）。
        ["git", "-C", str(repo), "-c", "core.quotePath=false",
         "log", "-p", "--no-color", "--all", "--format=commit %H"],
        capture_output=True, text=True, check=True,
        encoding="utf-8", errors="replace",
    ).stdout
    if log is None:  # 极端情况下 stdout 可能是 None，别让它变成 AttributeError
        log = ""
    hits = []
    commit = "unknown"
    path = "?"
    skipping = False
    for line in log.splitlines():
        if line.startswith("commit "):
            commit = line.split()[1][:12]
            continue
        if line.startswith("diff --git "):
            path = parse_diff_path(line)
            skipping = path == allowlist.name  # 豁免清单自身不参与历史扫描
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        if skipping:
            continue
        scan_text(line[1:], path, commit, entries, hits)
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", action="store_true")
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--root", default=None, help="被扫描仓库根目录（默认本仓库）")
    args = ap.parse_args()
    repo = Path(args.root).resolve() if args.root else REPO
    if not (repo / ".git").exists():
        print(f"[ERROR] 不是 git 仓库: {repo}")
        return 1
    allowlist = repo / ALLOWLIST.name
    do_tree = args.tree or not (args.tree or args.history)
    do_hist = args.history or not (args.tree or args.history)

    entries = load_allowlist(allowlist)
    hits = []
    if do_tree:
        hits += tree_scan(entries, repo, allowlist)
    if do_hist:
        hits += history_scan(entries, repo, allowlist)

    if not hits:
        scope = "+".join([s for s, on in (("tree", do_tree), ("history", do_hist)) if on])
        print(f"OK: 未发现未豁免的敏感信息（{scope}）")
        return 0

    print(f"FAIL: 发现 {len(hits)} 处敏感信息命中")
    seen = set()
    for path, lineno, kind, text in hits:
        key = (path, lineno, kind)
        if key in seen:
            continue
        seen.add(key)
        print(f"  [{kind}] {path}:{lineno} {text}")
    print("\n处理方式：删掉/替换为占位符，或写入 .secrets-allowlist 并注明理由。")
    return 1


if __name__ == "__main__":
    _utf8_stdout()
    raise SystemExit(main())
