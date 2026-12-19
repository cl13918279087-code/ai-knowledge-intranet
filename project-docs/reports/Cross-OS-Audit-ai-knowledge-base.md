# Cross-OS Audit Report — ai-knowledge-base

> **说明**：本文是公开仓库副本。为公开发布，已做如下脱敏：本机用户名与绝对路径
> 替换为 `<user>` / `<host>`，真实姓名替换为"项目 Owner"，助手运行时目录名替换为
> `.assistant-runtime`，私网地址替换为文档专用段（203.0.113.0/24）与 `.invalid`
> 域名。历史内容与数字未改动。

**Audit object:** `https://github.com/cl13918279087-code/ai-knowledge-base` (private)
**Commit audited:** `a578f7a` (main, 2026-08-01)
**Audit date:** 2026-12-12
**Auditor role:** Senior banking enterprise architect (platform / R&D efficiency)
**Audit basis:** full source read, automated static scan (127 files), manual review of auth / retrieval / upload / file-serving paths, CI run history on GitHub
**Audit conclusion:** **REJECT — not fit for cross-OS deployment in its current form**

---

## 1. Executive Summary

The repository is a working single-machine macOS prototype, not a deployable product. It runs only on the author's laptop, and only because that laptop already contains the directory layout, the Homebrew Python 3.14, the launchd jobs, the HuggingFace cache, and a pre-populated Qdrant collection.

For the stated goal — a **cross-OS universal knowledge base component** usable on Windows Server, Linux, and macOS inside a bank intranet — five findings are blocking:

1. The application cannot start on any machine that is not the author's, because 37 absolute `/Users/...` paths and missing parent-directory creation are executed at import time.
2. Authentication and authorization are implemented but **never wired to any of the 45 API endpoints**. Every endpoint is anonymous, including upload and delete.
3. Retrieval applies **no permission filter at all** — `query_filter` appears zero times in the codebase. All documents are searchable by everyone regardless of classification.
4. CI has **never passed**. The last five runs are all failures; one ran for 3,581 hours before being killed.
5. The declared dependency list is missing 14 imported packages, so a clean `pip install -r requirements.txt` cannot even import the service.

The engineering quality of individual modules is not the problem — the auth module, the hybrid retrieval, and the error-code layer are reasonably structured. The problem is that none of them are connected, configured, or tested as a system.

---

## 2. Audit Method and Evidence Base

| Item | Value |
| --- | --- |
| Files (excluding `.git`) | 127 |
| Python files | 40 |
| Python effective LOC | 9,240 |
| Markdown files | 38 |
| API endpoints | 45 |
| Endpoints with auth dependency | **0** |
| Test files | 7 |
| CI workflows | 1 (ubuntu-only, currently red) |
| Hardcoded `/Users/...` references | 37 across 16 files |
| Hardcoded `/tmp` references | 27 across 10 files |
| Bare `open()` / `read_text()` without encoding | 17 |
| Declared requirements | 13 |
| Third-party imports | 22 |
| Imports missing from requirements | **14** |

Audit performed as: automated scan (`audit_scan.py`, reproducible), then manual verification of every P0 claim against source lines and GitHub Actions history. All findings below cite file and line. No finding is based on inference alone.

---

## 3. Scorecard

| Dimension | Score (0-5) | Judgement |
| --- | --- | --- |
| Cross-OS portability | 0.5 | Runs on one macOS laptop only |
| Deployment reproducibility | 1.0 | No lockfile discipline, no working compose, no bootstrap |
| Security architecture | 0.5 | Auth exists but disconnected; no data isolation |
| Data governance / compliance | 0.5 | No classification, no masking, no audit trail |
| Engineering quality | 2.5 | Modules are readable; system integration is absent |
| Test and CI credibility | 0.5 | Tests require live infrastructure; CI never green |
| Operability | 1.5 | launchd + shell scripts, macOS-only |
| **Overall** | **1.0 / 5** | **Reject** |

---

## 4. P0 — Blocking Findings

### C-01 The application cannot start outside the author's machine

Evidence:

1. `src/config.py:11-12` — `DOCUMENTS_DIR = Path("/Users/<user>/AI知识库/知识库基础文档")`, `UPLOAD_DIR = Path("/Users/<user>/AI知识库/project/uploads")`.
2. `src/config.py:22` — embedding model path pinned to `/Users/<user>/.cache/huggingface/hub/models--moka-ai--m3e-base/snapshots/764b537...`.
3. `src/routers/documents.py:26` — `UPLOAD_DIR.mkdir(exist_ok=True)` runs at import time, without `parents=True`. On a clean Windows or Linux host the parent does not exist, so **importing the router raises `FileNotFoundError` and the service never binds a port**.
4. `src/config.py` never creates `DOCUMENTS_DIR`; first upload fails with the same class of error.

Impact: the artifact is not a product, it is a snapshot of one workstation. Any CI runner, any container, any second developer gets a hard failure at startup.

### C-02 Authentication and authorization are dead code

Evidence:

1. 45 routes declared, **zero** use `Depends(get_current_user)` or `require_permission`.
2. `src/auth.py:328` — `ALLOW_ALL` defaults to `True` (`AUTH_ENABLED` unset ⇒ auth disabled).
3. `src/permissions.py:291` — `PermissionGuard` class exists; grep shows it is never instantiated or registered as middleware.
4. `src/api_server.py:74-76` — fallback stubs `lambda: None` silently replace the real guards when import fails.
5. `src/auth.py:161,170` — default accounts `admin/admin123` and `test/test123` are created in code.
6. `src/auth.py:178-183` — password hashing is a single SHA-256 with a per-user salt, no KDF, no iteration count, no pepper.

Impact in a bank context: anonymous users can upload, delete, and read the entire corpus. This is a direct violation of least privilege and of any audit requirement demanding authenticated access to internally classified documents.

### C-03 Retrieval performs no permission filtering

Evidence:

1. `grep -rn "query_filter" src` → **0 matches**.
2. The only Qdrant filters present are `scroll_filter` on `source`, used for deletion in `src/services/document.py:70,95`.
3. `src/services/retrieval.py:153` and `src/rag_retriever.py:92,111` issue searches with `with_payload=True` and no filter argument.

Impact: even if C-02 is fixed, the retrieval layer would still return chunks from documents the caller must not see. This is the "retrieve first, then think about masking" anti-pattern — unacceptable for a knowledge base holding HR, compensation, or credit policy material.

### C-04 CI has never been green

Evidence — `gh run list` on the repository:

1. `30690217777` (dev, 2026-08-01) — failure, 2m20s.
2. `29179196720` (main, 2026-07-12) — failure, **3,581 hours** elapsed.
3. `29179185363`, `29148215370`, `29146318110` — all failure.

Additional structural problems in `.github/workflows/ci.yml`:

1. Single runner `ubuntu-latest`, Python 3.11 only — no Windows, no macOS. A cross-OS project with a single-OS pipeline has no evidence of portability.
2. Tests require live Qdrant (`services: qdrant`) and a live Ollama at `localhost:11434`, which is not provisioned. The suite therefore cannot pass by construction.
3. No `pip` cache, no pinned action SHAs, no timeout, no concurrency cancellation — the 3,581-hour run is the direct consequence of the missing timeout.

Impact: there is no regression safety net. Every merge is an unverified change.

### C-05 Arbitrary file read via `/api/files/{path}`

Evidence — `src/routers/system.py:174-181`:

```python
safe_dir = "/tmp"
filepath = os.path.realpath(os.path.join(safe_dir, urllib.parse.unquote(path)))
if not filepath.startswith(safe_dir):
    return JSONResponse(status_code=403, ...)
```

Two defects:

1. **Prefix comparison instead of path containment.** `realpath("/tmp/../tmpfoo/x")` yields `/tmpfoo/x`, which still satisfies `startswith("/tmp")`. The correct check is `Path(filepath).is_relative_to(safe_dir)` (3.9+) or a `commonpath` comparison.
2. **No per-user ownership.** The entire `/tmp` tree — including `upload_status.json` and every other user's generated audio and infographics — is readable by anyone who guesses a name. That is an IDOR, and on Windows the endpoint simply does not work because `/tmp` does not exist.

### C-06 Document identity is unstable across restarts

Evidence — `src/routers/documents.py:298`:

```python
content_hash = hash(content)
hash_based_doc_id = f"{abs(content_hash):016x}{ext}"
```

Python's builtin `hash()` on `bytes` is salted per process (`PYTHONHASHSEED`). Consequences:

1. `doc_id` changes on every restart, so all client-side links, bookmarks, and stored references break.
2. The idempotency check (dedupe by content) silently stops working after a restart, producing duplicate vectors.
3. Collision space is 64-bit and non-cryptographic; a deliberate collision is trivial.

Correct approach: `hashlib.sha256(content).hexdigest()[:32]`.

### C-07 Dependency manifest is unusable

Evidence: `requirements.txt` declares 13 packages. The code imports 22 third-party modules. Missing:

`fitz` (PyMuPDF), `PIL` (Pillow), `docx` (python-docx), `pptx` (python-pptx), `openpyxl`, `jieba`, `numpy`, `jwt` (PyJWT), `Crypto` (pycryptodome), `pytesseract`, `tqdm`, `edge_tts`, `starlette`, `pytest`.

Impact: `pip install -r requirements.txt` on a clean host produces an environment where `import api_server` fails immediately. This alone invalidates the deployment instructions.

---

## 5. P1 — High-Risk Findings

### H-01 Platform-specific runtime is hard-coded

1. `src/content_gen/tts_generator.py:382` — `PY314 = "/opt/homebrew/bin/python3.14"` used to spawn edge-tts subprocesses.
2. `src/content_gen/tts_generator.py:260,402` — `say` command, macOS only.
3. `ffmpeg` invoked as a bare binary at `265,405,431,449,457` with no presence check and no Windows path resolution.
4. `scripts/com.zhiru.ai-knowledge-{server,health}.plist` — launchd, macOS only.
5. `start_service.sh:6` — `/opt/homebrew/Cellar/python@3.14/3.14.1_1/bin/python3.14`, a version-pinned Cellar path that breaks on any Homebrew upgrade.

### H-02 All operational scripts are macOS/Linux shell with absolute paths

Eight `.sh` files, all containing `/Users/<user>/...` (`start_service.sh`, `scripts/start_service.sh`, `scripts/start_qdrant.sh`, `scripts/monitor.sh`, `scripts/daily_report.sh`, `scripts/gitflow.sh`, `scripts/bump_version.sh`, `deploy/build.sh`). There is no Windows equivalent (no `.ps1`, no `.bat`), and `start_service.sh` exists twice with divergent content.

### H-03 Text I/O without explicit encoding — 17 sites

Examples: `src/api_server.py:302`, `src/channels/wecom_callback.py:41`, `src/channels/wecom_webhook.py:105`, `src/routers/documents.py:164,179`, `src/content_gen/tts_generator.py:443`, `tests/test_evaluation.py:127`.

On Windows the default is `cp936` in a Chinese locale, so every Chinese document name and every JSON state file is corrupted on write or raises `UnicodeDecodeError` on read. This is the single most common cause of "works on my Mac, broken on the bank's Windows jump host".

### H-04 Container assets are broken

1. `deploy/Dockerfile` — `COPY *.md . 2>/dev/null || true` is invalid Dockerfile syntax; `2>/dev/null` is passed as arguments, not shell redirection.
2. `deploy/Dockerfile` — installs `uv` via `curl | sh`, which fails on an air-gapped intranet and is a supply-chain risk.
3. `deploy/docker-compose.yml:43` — binds `/Users/<user>/.cache/huggingface` from the host; unusable on Windows/Linux.
4. No `.dockerignore`; the build context includes `.git` and `logs/` (4.8 MB today, unbounded over time).
5. Qdrant healthcheck depends on `curl` inside an image that may not ship it.

### H-05 No licence, no environment template, no governance artifacts

1. No `LICENSE` file.
2. No `.env.example`; all configuration is implicit in the author's machine.
3. No data classification scheme, no masking implementation, no retention policy, no DLP hook.

### H-06 Upload path lacks content validation

`src/routers/documents.py:277-350` validates only the file extension. There is no magic-byte check, no MIME verification, no archive-bomb guard, no AV hook, and the entire 50 MB payload is read into memory (`content = await file.read()`) before any check.

### H-07 Front-end HTML injection surface

`frontend/app.js` uses `innerHTML` in 49 places. The markdown renderer escapes first (`escHtml` at line 1831), which mitigates the main path, but line 2194 concatenates a server-provided path into an `<img src=...>` attribute without escaping. Low exploitability today, but it is exactly the pattern that becomes an XSS after the next refactor.

### H-08 Audit logging is implemented but not connected

`permissions.log_action` exists (`src/permissions.py:252`) and is never called from any router. There is therefore no record of who uploaded, deleted, or queried what — a hard requirement for any bank knowledge repository.

### H-09 Background vectorization has no concurrency control

`src/routers/documents.py` spawns `threading.Thread(..., daemon=True)` per upload with no pool, no queue, and no bound. A batch of 200 uploads creates 200 concurrent embedding jobs on the same host, which will exhaust memory and saturate the embedding model.

### H-10 No versioned API contract

45 endpoints, no OpenAPI snapshot committed, no schema versioning. Clients cannot be generated, and breaking changes cannot be detected.

---

## 6. P2 — Engineering Debt

1. **Version drift:** `src/config.py:5` says `0.5.6`; docs reference `v0.4.x`; README references yet another number.
2. **Runtime logs committed:** 11 `.log` files are tracked in the repository.
3. **Duplicated entrypoints:** root `start_service.sh` and `scripts/start_service.sh` diverge.
4. **Tests are integration-only:** all 7 test modules need live Qdrant and Ollama; there is no unit-level isolation, so nothing runs in a plain CI container.
5. **Mixed naming:** Chinese and English filenames interleaved, with no lint, no formatter, and no type checking in the pipeline.
6. **Dead configuration:** `src/schemas.py:208` defaults `output_dir` to `/tmp`; `src/routers/system.py:142,174` document `/tmp` semantics in user-facing docstrings.

---

## 7. Cross-OS Compatibility Matrix (as-is)

| Capability | Windows | Linux | macOS | Root cause |
| --- | --- | --- | --- | --- |
| Start service | Fail | Fail | Pass (author only) | C-01, H-01 |
| Upload document | Fail | Fail | Pass | C-01 `mkdir` without `parents` |
| Vectorize | Fail | Fail | Pass | Hardcoded model cache path |
| Search | Pass if Qdrant manual | Pass if Qdrant manual | Pass | No filter, but path-independent |
| File preview | Fail | Partial | Pass | Hardcoded `/tmp`, C-05 |
| TTS | Fail | Fail | Pass | `say`, `/opt/homebrew`, `ffmpeg` |
| Service supervision | Fail | Fail | Pass | launchd only |
| Container deploy | Fail | Fail | Fail | H-04 |
| CI verification | None | Red | None | C-04 |

---

## 8. Remediation Plan

### Phase 1 — Make it runnable anywhere (1 week)

1. Introduce a path abstraction layer: single `AIKB_HOME` (default `~/AIKnowledgeBase`), all directories derived, `mkdir(parents=True, exist_ok=True)` at an explicit bootstrap step, never at import.
2. Externalise all configuration to environment variables with defaults; ship `.env.example`.
3. Replace every `open()` / `read_text()` / `write_text()` with explicit `encoding="utf-8"`, and normalise filenames (Windows reserved names, illegal characters, NFC, length cap).
4. Replace shell launchers and launchd plists with a Python entrypoint (`init / check / serve / start / stop / status`) using a PID file.
5. Fix `requirements.txt` to cover all 22 imports with pinned versions.
6. Replace `hash()` with `hashlib.sha256` for `doc_id`.

Acceptance: on a clean Windows, Linux and macOS runner, `pip install -r requirements.txt` then the service starts, accepts an upload, and answers a query.

### Phase 2 — Close the security gap (2 weeks)

1. Wire `Depends(get_current_user)` and `require_permission` onto every route; make the guard fail-closed when auth cannot be loaded (delete the `lambda: None` stubs).
2. Remove default accounts; force credential provisioning on first boot; migrate password hashing to `argon2id` or `bcrypt`.
3. Add a `security_level` / `department` / `tenant` field to every chunk payload, and pass a mandatory Qdrant `query_filter` built from the caller's claims. Default deny.
4. Fix `/api/files` with `is_relative_to` plus per-user ownership, and move generated artifacts under `AIKB_HOME/generated`.
5. Enable `log_action` on upload, delete, download, and search; write to an append-only sink.
6. Add magic-byte validation, size streaming, and an AV hook on upload.

Acceptance: an anonymous request to any non-health endpoint returns 401; a viewer querying a document above their clearance returns zero chunks; the audit log contains one entry per privileged action.

### Phase 3 — Make it verifiable and operable (2 weeks)

1. Split tests: unit tests with no external services (run everywhere), integration tests behind a marker.
2. Build a three-OS CI matrix (ubuntu / windows / macos × Python 3.11 / 3.12) with `timeout-minutes`, concurrency cancellation, pinned action SHAs, and a hard-coded-path scan gate.
3. Rewrite `deploy/Dockerfile` (two-stage, no `curl | sh`, no invalid `COPY *.md`) and `docker-compose.yml` (named volumes, `${VAR:-default}`), add `.dockerignore`.
4. Commit an OpenAPI snapshot; fail CI on contract drift.
5. Add `LICENSE`, `SECURITY.md`, and a data-classification note.

Acceptance: CI green on all six matrix legs; `docker compose config` and image build succeed on a clean host; a deliberately introduced absolute path fails the pipeline.

---

## 9. Relationship to Work Already Delivered

The `app/` directory merged into `ai-knowledge-intranet` as PR #8 (`1a45cb8`) already implements Phase 1 in full, with evidence:

1. 28 portability tests green on ubuntu / windows / macos × Python 3.11 / 3.12.
2. `src/paths.py` providing `AIKB_HOME`, filename sanitising, NFC, UTF-8/LF, atomic writes.
3. `manage.py` replacing shell scripts and launchd.
4. Dependency manifest completed and pinned.
5. Compose and Dockerfile rebuilt without host bindings.

Phases 2 and 3 remain open. Phase 2 is the one that matters for a bank: the current port is cross-OS correct but still anonymous and unfiltered.

---

## 10. Final Judgement

**Reject.**

Cross-OS portability is solvable and largely solved. The findings that keep this out of a bank intranet are architectural, not cosmetic: an authentication layer that is written but not connected, a retrieval path with no authorization filter, and a pipeline that has never passed. Shipping a knowledge base where any anonymous caller can enumerate HR and credit-policy documents is not a portability defect — it is an access-control failure with regulatory consequences.

Recommended path: accept the Phase 1 work already merged, then treat Phase 2 as the release gate. Do not expose this service to any network segment before Phase 2 acceptance criteria are met.
