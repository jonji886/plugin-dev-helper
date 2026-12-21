"""黄金集对 validate_plugin_project 的覆盖防护（ADR-005 缺口 1 的回归锁）。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "benchmark" / "mcp_golden.json"


def _pv_cases() -> list[dict]:
    doc = json.loads(GOLDEN.read_text(encoding="utf-8"))
    return [c for c in doc["cases"] if c["tool"] == "validate_plugin_project"]


def test_golden_covers_validate_plugin_project() -> None:
    cases = _pv_cases()
    ids = {c["id"] for c in cases}
    assert {"MCP-PV01", "MCP-PV02", "MCP-PV03", "MCP-PV04"} <= ids


def test_pv_fixtures_exist() -> None:
    """用例引用的 fixture 必须真实存在，否则黄金集会静默失去意义。"""
    for case in _pv_cases():
        project_dir = case["arguments"]["project_dir"]
        if "__definitely_missing_dir__" in project_dir:
            resolved = project_dir.replace("{repo_root}", str(ROOT))
            assert not Path(resolved).exists()
            continue
        resolved = project_dir.replace("{repo_root}", str(ROOT))
        assert Path(resolved).is_dir(), f"{case['id']} 引用的工程目录不存在: {resolved}"


def test_pv_expect_no_fabricated_build() -> None:
    """通过用例不得声称类型检查/构建已执行（诚实性边界）。"""
    happy = next(c for c in _pv_cases() if c["id"] == "MCP-PV01")
    equals = happy["expect"]["equals"]
    assert equals["build_status"] == "NOT_RUN"
    assert equals["typecheck_status"] == "SKIPPED"


def test_placeholder_substitution() -> None:
    from scripts.run_mcp_eval import substitute_placeholders

    out = substitute_placeholders({"project_dir": "{repo_root}/demos/x", "n": 1, "l": ["{repo_root}"]})
    assert out["project_dir"] == f"{ROOT}/demos/x"
    assert out["n"] == 1
    assert out["l"] == [str(ROOT)]
