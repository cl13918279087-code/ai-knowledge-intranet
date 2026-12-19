# -*- coding: utf-8 -*-
"""`tools/check_coverage.py` 的回归测试。

门禁工具自己没人管的时候，最简单的失效方式就是"永远返回 0"。
所以这里除了测正常判定，还要专门测三条会让门禁失效的路径：
1. 输入文件缺失时默认放行（本地合理），CI 传 `--require` 必须判失败；
2. 棘轮基线被下调时必须判失败——否则"改小门槛"没人拦得住；
3. 阈值不能高到连实测都过不了，否则门禁会变成天天红的噪音，团队就会加 `|| true`。
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
SCRIPT = APP_DIR / "tools" / "check_coverage.py"

#: CI 六个平台实测覆盖率（run 49294439346，六个平台数值完全一致）。
#: 门槛必须 ≤ 实测，否则门禁永远红；这比"等它红了再说"便宜得多。
MEASURED = {
    "src/acl.py": 100.0,
    "src/answer_policy.py": 80.0,
    "src/api_server.py": 81.0,
    "src/artifacts.py": 97.9,
    "src/auth.py": 80.5,
    "src/channels/wecom_callback.py": 53.0,
    "src/config.py": 100.0,
    "src/content_gen/__init__.py": 100.0,
    "src/content_gen/infographic_generator.py": 93.0,
    "src/content_gen/ppt_generator.py": 76.0,
    "src/content_gen/tts_generator.py": 59.0,
    "src/errors.py": 74.3,
    "src/hit_normalizer.py": 100.0,
    "src/middleware.py": 98.0,
    "src/model_cache.py": 100.0,
    "src/paths.py": 92.7,
    "src/routers/__init__.py": 100.0,
    "src/routers/batch_upload.py": 84.0,
    "src/routers/chat.py": 70.0,
    "src/routers/documents.py": 80.0,
    "src/routers/generate.py": 73.0,
    "src/routers/search.py": 83.0,
    "src/routers/summarize.py": 71.0,
    "src/routers/synthesize.py": 83.0,
    "src/routers/system.py": 88.0,
    "src/schemas.py": 85.0,
    "src/security.py": 87.4,
    "src/security_policy.py": 95.8,
    "src/services/__init__.py": 100.0,
    "src/services/content_gen.py": 97.0,
    "src/services/document.py": 100.0,
    "src/services/retrieval.py": 94.0,
    "src/task_pool.py": 96.3,
    "src/vectorizer.py": 87.0,
}


def run(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )


def load_module():
    spec = importlib.util.spec_from_file_location("check_coverage_under_test", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_coverage(path: Path, overrides: dict | None = None, total: float = 99.0) -> Path:
    """写一份覆盖率报告；默认所有模块都给高分，overrides 用来制造某个模块不达标。"""
    files = {name: 99.0 for name in MEASURED}
    files.update(overrides or {})
    payload = {
        "files": {name: {"summary": {"percent_covered": pct}} for name, pct in files.items()},
        "totals": {"percent_covered": total},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_all_modules_above_threshold_passes(tmp_path):
    cov = write_coverage(tmp_path / "coverage.json")
    result = run(str(cov))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "覆盖率门槛全部达标" in result.stdout


def test_module_below_threshold_fails(tmp_path):
    cov = write_coverage(tmp_path / "coverage.json", {"src/security.py": 10.0})
    result = run(str(cov))
    assert result.returncode == 1
    assert "FAIL" in result.stdout


def test_missing_module_is_a_failure_not_a_skip(tmp_path):
    """报告里缺一个模块，通常意味着覆盖率报告生成过程出了问题，不是"覆盖率很高"。"""
    payload = {
        "files": {"src/security_policy.py": {"summary": {"percent_covered": 99.0}}},
        "totals": {"percent_covered": 99.0},
    }
    cov = tmp_path / "coverage.json"
    cov.write_text(json.dumps(payload), encoding="utf-8")
    result = run(str(cov))
    assert result.returncode == 1
    assert "缺失" in result.stdout


def test_missing_file_skips_by_default(tmp_path):
    result = run(str(tmp_path / "不存在.json"))
    assert result.returncode == 0
    assert "SKIP" in result.stdout


def test_missing_file_fails_when_required(tmp_path):
    """CI 传 --require：覆盖率报告没生成就是上游坏了，不能静默放行。"""
    result = run("--require", str(tmp_path / "不存在.json"))
    assert result.returncode == 2
    assert "FAIL" in result.stdout


def test_files_as_list_is_parsed(tmp_path):
    """coverage.py 新版把 files 写成列表，门禁也得认，否则会误判成"模块缺失"。"""
    payload = {
        "files": [
            {"file": name, "summary": {"percent_covered": 99.0}} for name in MEASURED
        ],
        "totals": {"percent_covered": 99.0},
    }
    cov = tmp_path / "coverage.json"
    cov.write_text(json.dumps(payload), encoding="utf-8")
    result = run(str(cov))
    assert result.returncode == 0, result.stdout


def test_thresholds_cover_every_module_with_a_measured_value():
    """门槛覆盖全部模块——只管几个模块，其余掉了也不响。"""
    mod = load_module()
    missing = [m for m in MEASURED if m not in mod.MODULE_THRESHOLDS]
    assert not missing, f"这些模块没有门槛：{missing}"


def test_thresholds_never_exceed_measured_coverage():
    """门槛高于实测就是天天红，团队随后会加 `|| true`，门禁名存实亡。"""
    mod = load_module()
    too_high = {
        m: (mod.MODULE_THRESHOLDS[m], measured)
        for m, measured in MEASURED.items()
        if mod.MODULE_THRESHOLDS[m] > measured
    }
    assert not too_high, f"门槛高于 CI 实测：{too_high}"


def test_ratchet_baseline_is_not_lowered():
    """棘轮只许上调：任何门槛低于基线，门禁自身必须先判失败。"""
    mod = load_module()
    for module, base in mod.FLOOR_BASELINE.items():
        assert mod.MODULE_THRESHOLDS.get(module, -1) >= base, f"{module} 门槛被下调"
    assert mod.GLOBAL_FLOOR >= mod.GLOBAL_FLOOR_BASELINE
    assert mod.GLOBAL_FLOOR >= 75.0


def test_lowered_threshold_is_rejected_at_runtime(tmp_path):
    """模拟"有人把门槛改小"：把脚本复制一份改小门槛，运行时应直接判失败。"""
    broken = tmp_path / "check_coverage_broken.py"
    broken.write_text(
        SCRIPT.read_text(encoding="utf-8").replace(
            '"src/artifacts.py": 95,', '"src/artifacts.py": 1,'
        ).replace('GLOBAL_FLOOR = 75.0', 'GLOBAL_FLOOR = 5.0'),
        encoding="utf-8",
    )
    cov = write_coverage(tmp_path / "coverage.json")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        [sys.executable, str(broken), str(cov)],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
    )
    assert result.returncode == 1
    assert "棘轮" in result.stdout
