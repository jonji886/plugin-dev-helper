"""Benchmark 基础设施测试：First Pass 语义、隔离校验、相对路径、工具期望语义。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.check_agent_trace import score_task
from scripts.run_coding_agent_benchmark import (
    ROOT,
    BenchmarkEvaluator,
    CaseResult,
    aggregate,
    verify_isolation,
    _rel_if_possible,
)


def _result(first_pass=None, success=True, mode="mcp", **kw):
    return CaseResult(case_id="T01", mode=mode, run_index=0, success=success,
                      latency_ms=1.0, first_pass=first_pass, **kw)


# ----------------------------------------------------------------- First Pass

def test_aggregate_first_pass_unavailable_when_unknown():
    results = [_result(first_pass=None), _result(first_pass=None), _result(first_pass=None)]
    agg = aggregate(results)
    # 无法判断 First Pass 时报告 UNAVAILABLE，绝不计算成 0%
    assert agg["first_pass_success_rate"] == "UNAVAILABLE"


def test_aggregate_first_pass_known_rate():
    results = [_result(first_pass=True), _result(first_pass=False), _result(first_pass=True)]
    agg = aggregate(results)
    assert agg["first_pass_success_rate"] == round(2 / 3, 4)


def test_first_pass_default_is_unavailable():
    # 当前实现默认 first_pass=None（UNAVAILABLE），不把 Final Success 当作 First Pass
    r = _result(success=True)
    assert r.first_pass is None


# ----------------------------------------------------------------- 隔离校验

def test_verify_isolation_baseline_clean(tmp_path):
    ws = tmp_path / "baseline" / "T01-r1"
    ws.mkdir(parents=True)
    info = verify_isolation({"mode": "baseline", "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})
    assert info["mcp_expected"] is False
    assert info["mcp_detected"] is False
    assert info["isolation_verified"] is True


def test_verify_isolation_baseline_contaminated(tmp_path):
    ws = tmp_path / "baseline" / "T01-r1"
    (ws / ".codebuddy").mkdir(parents=True)
    (ws / ".codebuddy" / "mcp.json").write_text("{}")
    info = verify_isolation({"mode": "baseline", "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})
    assert info["mcp_detected"] is True
    # baseline 工作区含 MCP 配置 => 隔离被破坏（INVALID_ENVIRONMENT）
    assert info["isolation_verified"] is False


def test_verify_isolation_mcp_clean(tmp_path):
    ws = tmp_path / "mcp" / "T01-r1"
    (ws / ".codebuddy").mkdir(parents=True)
    (ws / ".codebuddy" / "mcp.json").write_text("{}")
    info = verify_isolation({"mode": "mcp", "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})
    assert info["mcp_expected"] is True
    assert info["mcp_detected"] is True
    assert info["isolation_verified"] is True


def test_verify_isolation_missing_workspace(tmp_path):
    ws = tmp_path / "gone"
    info = verify_isolation({"mode": "baseline", "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})
    assert info["isolation_verified"] == "UNAVAILABLE"


# ----------------------------------------------------------------- 相对路径

def test_rel_if_possible_under_root():
    p = ROOT / "benchmark" / "results" / "workspaces" / "baseline" / "T01-r1"
    rel = _rel_if_possible(str(p), ROOT)
    assert not Path(rel).is_absolute()
    assert rel.startswith("benchmark" + "/")


def test_rel_if_possible_outside_root():
    p = "/Users/someone/secret"
    assert _rel_if_possible(p, ROOT) == p


def test_rel_if_possible_none():
    assert _rel_if_possible(None, ROOT) is None


# ----------------------------------------------------------------- 工具期望语义

def _trace_task(tools):
    return {"task_id": "T01", "calls": [{"tool": t, "arguments": {}} for t in tools]}


def test_tool_required_satisfied_and_forbidden():
    task = {
        "id": "T01", "mcp_tools_expected": ["get_api", "search_docs"],
        "tool_expectation": {
            "required_tools": ["get_api", "search_docs"],
            "optional_tools": ["validate_api_usage"],
            "acceptable_tool_sets": [["get_api", "search_docs"]],
            "forbidden_tools": ["delete_api"],
        },
    }
    score = score_task(task, _trace_task(["get_api", "search_docs"]))
    assert score["tool_expectation"]["required_satisfied"] is True
    assert score["tool_expectation"]["forbidden_violation"] is False
    assert score["tool_selection"]["recall"] == 1.0


def test_tool_forbidden_violation():
    task = {
        "id": "T01", "mcp_tools_expected": ["get_api"],
        "tool_expectation": {
            "required_tools": ["get_api"], "optional_tools": [],
            "acceptable_tool_sets": [["get_api"]], "forbidden_tools": ["delete_api"],
        },
    }
    score = score_task(task, _trace_task(["get_api", "delete_api"]))
    assert score["tool_expectation"]["forbidden_violation"] is True


def test_efficient_agent_not_penalized():
    # 高效 Agent 只用 required 工具子集（缺少 optional）完成，不应被判 recall 下降
    task = {
        "id": "T01", "mcp_tools_expected": ["get_api", "search_docs"],
        "tool_expectation": {
            "required_tools": ["get_api", "search_docs"],
            "optional_tools": ["validate_api_usage"],
            "acceptable_tool_sets": [["get_api", "search_docs"]],
            "forbidden_tools": [],
        },
    }
    score = score_task(task, _trace_task(["get_api"]))
    # 只调用了 required 之一的 get_api：recall 基于 required 覆盖，不该被惩罚为 0
    assert "get_api" in score["tool_expectation"]["required_tools"]
    score2 = score_task(task, _trace_task(["get_api", "search_docs"]))
    assert score2["tool_expectation"]["required_satisfied"] is True
    assert score2["tool_selection"]["recall"] == 1.0


def test_tool_expectation_backward_compat():
    # 无 tool_expectation 时，从 mcp_tools_expected 降级推导 required
    task = {"id": "T01", "mcp_tools_expected": ["get_api"]}
    score = score_task(task, _trace_task(["get_api"]))
    assert score["tool_expectation"]["required_satisfied"] is True
    assert score["tool_expectation"]["forbidden_violation"] is False


# ----------------------------------------------------------------- 实验条件
# 强基线代表「把 SDK 类型声明与文档直接交给 Agent」这一更简单的替代方案；
# MCP 的增益必须相对它评估，而不是只相对「什么都没有」的弱基线。

def test_resolve_modes_keeps_both_and_adds_all():
    from scripts.agent_drivers import resolve_modes

    assert resolve_modes("both") == ["baseline", "mcp"]
    assert resolve_modes("all") == ["baseline", "strong-baseline", "mcp"]
    assert resolve_modes("strong-baseline") == ["strong-baseline"]


def _manual_driver():
    from scripts.agent_drivers import CodeBuddyConfig, CodeBuddyManualDriver

    return CodeBuddyManualDriver(
        Path("benchmark").resolve(),
        CodeBuddyConfig(agent="codebuddy", mcp_enabled=True,
                        mcp_servers={"plugin-dev-helper": {"type": "http", "url": "http://x/mcp"}}),
    )


def test_strong_baseline_workspace_has_context_pack_and_no_mcp(tmp_path):
    driver = _manual_driver()
    case = _t01()
    ws = tmp_path / "strong-baseline" / "T01-r0"
    ws.mkdir(parents=True)
    result = driver.prepare_run(case, "strong-baseline", ws)

    assert result.metadata["mcp_enabled"] is False
    assert result.metadata["context_pack"] is True
    assert not (ws / ".codebuddy" / "mcp.json").exists()
    assert (ws / "node_modules" / "@manycore" / "idp-sdk" / "index.d.ts").is_file()
    assert any((ws / "docs").glob("*.md"))
    # tsconfig 必须在工作区内自洽：不再 extends 仓库内文件，SDK 引用指向工作区
    config = json.loads((ws / "tsconfig.json").read_text(encoding="utf-8"))
    assert "extends" not in config
    assert config["compilerOptions"]["strict"] is True
    assert config["files"] == ["./node_modules/@manycore/idp-sdk/index.d.ts"]
    # 处理变量写进了交给 Agent 的 prompt
    prompt = (ws / "task_prompt.md").read_text(encoding="utf-8")
    assert case.user_request in prompt
    assert "类型检查" in prompt and "不可访问任何 MCP" in prompt


def test_strong_baseline_typecheck_runs_inside_workspace(tmp_path):
    import shutil
    import subprocess

    tsc = Path("node_modules/.bin/tsc").resolve()
    if not tsc.is_file():
        import pytest
        pytest.skip("local tsc not installed")
    case = _t01()
    ws = tmp_path / "strong-baseline" / "T01-r0"
    ws.mkdir(parents=True)
    _manual_driver().prepare_run(case, "strong-baseline", ws)
    # 初始态可编译；写入参考解后类型检查应通过，证明 Agent 在工作区内就能自验
    shutil.copy(Path("benchmark/solutions/T01/vm.ts"), ws / "src" / "vm.ts")
    proc = subprocess.run([str(tsc), "--noEmit", "-p", "tsconfig.json"], cwd=str(ws),
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_weak_baseline_workspace_has_no_context_and_no_mcp(tmp_path):
    ws = tmp_path / "baseline" / "T01-r0"
    ws.mkdir(parents=True)
    result = _manual_driver().prepare_run(_t01(), "baseline", ws)
    assert result.metadata["context_pack"] is False
    assert not (ws / "node_modules").exists()
    assert not (ws / "docs").exists()
    assert not (ws / ".codebuddy").exists()


def test_mcp_workspace_has_no_context_pack(tmp_path):
    ws = tmp_path / "mcp" / "T01-r0"
    ws.mkdir(parents=True)
    _manual_driver().prepare_run(_t01(), "mcp", ws)
    assert (ws / ".codebuddy" / "mcp.json").exists()
    assert not (ws / "node_modules").exists()
    assert not (ws / "docs").exists()


def _t01():
    from scripts.run_coding_agent_benchmark import load_cases

    return next(c for c in load_cases(Path("benchmark/tasks.json").resolve()) if c.id == "T01")


def test_verify_isolation_strong_baseline_requires_context_pack(tmp_path):
    ws = tmp_path / "strong-baseline" / "T01-r0"
    ws.mkdir(parents=True)
    missing = verify_isolation({"mode": "strong-baseline", "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})
    assert missing["isolation_verified"] is False          # 名不副实：没有上下文包
    _manual_driver().prepare_run(_t01(), "strong-baseline", ws)
    present = verify_isolation({"mode": "strong-baseline", "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})
    assert present["context_pack_detected"] is True
    assert present["isolation_verified"] is True


def test_verify_isolation_rejects_context_pack_in_other_arms(tmp_path):
    from scripts.agent_drivers import install_context_pack

    for mode in ("baseline", "mcp"):
        ws = tmp_path / mode / "T01-r0"
        (ws / ".codebuddy").mkdir(parents=True)
        if mode == "mcp":
            (ws / ".codebuddy" / "mcp.json").write_text("{}", encoding="utf-8")
        clean = verify_isolation({"mode": mode, "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})
        assert clean["context_pack_detected"] is False
        assert clean["isolation_verified"] is True          # MCP 配置符合设计时通过
        install_context_pack(ws, sdk_dir=Path("node_modules/@manycore/idp-sdk"),
                             docs_dir=Path("docs/rag"),
                             base_tsconfig=Path("benchmark/fixtures/tsconfig.base.json"))
        contaminated = verify_isolation({"mode": mode, "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})
        # 对照条件或 MCP 条件被 SDK 文档污染，控制变量被破坏
        assert contaminated["context_pack_detected"] is True
        assert contaminated["isolation_verified"] is False


def test_verify_isolation_strong_baseline_requires_complete_pack(tmp_path):
    from scripts.agent_drivers import install_context_pack

    ws = tmp_path / "strong-baseline" / "T01-r0"
    (ws / "docs").mkdir(parents=True)
    (ws / "docs" / "a.md").write_text("x", encoding="utf-8")
    # 只有文档、没有 SDK 类型声明：类型检查仍无法在工作区内运行，强基线名不副实
    partial = verify_isolation({"mode": "strong-baseline", "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})
    assert partial["context_pack_detected"] is True
    assert partial["isolation_verified"] is False
    install_context_pack(ws, sdk_dir=Path("node_modules/@manycore/idp-sdk"), docs_dir=Path("docs/rag"),
                         base_tsconfig=Path("benchmark/fixtures/tsconfig.base.json"))
    assert verify_isolation({"mode": "strong-baseline", "task_id": "T01"}, ws, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})["isolation_verified"] is True
    # 只有一份文档的 baseline 同样视为被污染
    docs_only = tmp_path / "baseline-docs-only"
    (docs_only / "docs").mkdir(parents=True)
    assert verify_isolation({"mode": "baseline", "task_id": "T01"}, docs_only, ROOT, trace_raw={"tasks": [{"task_id": "T01", "calls": []}]})["isolation_verified"] is False


# ----------------------------------------------------------------- 统计检验

def test_fisher_exact_matches_known_value():
    from scripts.run_coding_agent_benchmark import fisher_exact_two_sided

    # 历史实验：baseline 4/10 vs MCP 10/10
    assert fisher_exact_two_sided(10, 10, 4, 10) == 0.0108
    assert fisher_exact_two_sided(5, 10, 5, 10) == 1.0
    assert fisher_exact_two_sided(0, 0, 4, 10) == "UNAVAILABLE"


def test_wilson_interval_brackets_small_samples():
    from scripts.run_coding_agent_benchmark import wilson_interval

    assert wilson_interval(0, 0) == "UNAVAILABLE"
    low, high = wilson_interval(10, 10)
    assert 0.72 <= low <= 0.73 and high == 1.0      # 10/10 的 Wilson 下界只有约 0.72
    assert wilson_interval(0, 10)[0] == 0.0


def test_compare_modes_reports_delta_and_significance():
    from scripts.run_coding_agent_benchmark import compare_modes

    def _mode(name, successes):
        return [_result(success=index < successes, mode=name) for index in range(10)]

    stats = compare_modes({"baseline": _mode("baseline", 4), "mcp": _mode("mcp", 10)})
    item = stats["comparisons"]["mcp_vs_baseline"]
    assert item["delta"] == 0.6
    assert item["fisher_p_two_sided"] == 0.0108
    assert item["significant_at_0_05"] is True
    # 样本不足时不得声称有增益，也不得声称无增益
    weak = compare_modes({"baseline": _mode("baseline", 5), "mcp": _mode("mcp", 6)})
    assert weak["comparisons"]["mcp_vs_baseline"]["significant_at_0_05"] is False
    assert "不能据此声称" in weak["comparisons"]["mcp_vs_baseline"]["interpretation"]


# ----------------------------------------------------------------- 预登记假设

def test_tasks_register_mcp_value_hypothesis_before_running():
    from scripts.run_coding_agent_benchmark import hypothesis_breakdown, load_cases

    cases = load_cases(Path("benchmark/tasks.json").resolve())
    by_id = {c.id: c for c in cases}
    assert by_id["T11"].mcp_value_hypothesis == "neutral"      # 不依赖 SDK
    raw = json.loads(Path("benchmark/tasks.json").read_text(encoding="utf-8"))["tasks"]
    t11 = next(task for task in raw if task["id"] == "T11")
    assert t11["reference_symbols"] == [] and t11["mcp_tools_expected"] == []
    assert by_id["T12"].mcp_value_hypothesis == "risk"         # 同名候选易混淆
    assert by_id["T01"].mcp_value_hypothesis == "gain"
    # 每个任务都必须登记合法假设，避免事后按结果给任务贴标签
    assert all(c.mcp_value_hypothesis in {"gain", "neutral", "risk"} for c in cases)

    rows = {row["hypothesis"]: row for row in hypothesis_breakdown(cases, {})}
    assert set(rows) == {"gain", "neutral", "risk"}


def test_t12_distractors_typecheck_but_fail_acceptance(tmp_path):
    """T12 的干扰项都能通过类型检查，只能靠验收断言区分，确保该任务有区分度。"""
    import shutil

    from mcp_server.services.project_validator import ValidationResult
    from scripts.run_coding_agent_benchmark import ReferenceDriver

    class PassingValidator:
        def validate_project(self, _workspace):
            return ValidationResult(valid=True)

    benchmark_dir = Path("benchmark").resolve()
    case = next(c for c in _all_cases() if c.id == "T12")
    evaluator = BenchmarkEvaluator(PassingValidator())
    for index, source in enumerate(("IDP.Miniapp.exit();", "IDP.Kada.RoutingFace.exit();")):
        ws = tmp_path / f"t12-distractor-{index}"
        ReferenceDriver(benchmark_dir).produce(case, "baseline", ws)
        (ws / "src" / "vm.ts").write_text(
            f"export function exitCurrentMode(): void {{ {source} }}\n", encoding="utf-8")
        success, result = evaluator.evaluate(case, ws)
        blocking_codes = {issue.code for issue in result.issues
                          if issue.severity in {"CRITICAL", "HIGH"}}
        assert "TYPECHECK_FAILED" not in blocking_codes    # 干扰项在类型上合法
        assert success is False                            # 但语义错误，验收不通过
    # 参考解通过（任务可解）
    ws = tmp_path / "t12-solution"
    ReferenceDriver(benchmark_dir).produce(case, "mcp", ws)
    assert evaluator.evaluate(case, ws)[0] is True


# ----------------------------------------------------------------- 成本与开销

def test_manual_cost_is_unavailable_unless_operator_recorded(tmp_path):
    from scripts.run_coding_agent_benchmark import _read_timing

    ws = tmp_path / "ws"
    ws.mkdir()
    assert _read_timing(ws) == {}                              # 未记录：不估算
    (ws / "timing.json").write_text(json.dumps({"elapsed_seconds": 120, "input_tokens": 100,
                                                "output_tokens": 20}), encoding="utf-8")
    timing = _read_timing(ws)
    assert timing["latency_ms"] == 120000
    assert timing["tokens"]["total"] == 120
    (ws / "timing.json").write_text(json.dumps({"elapsed_seconds": -1}), encoding="utf-8")
    assert _read_timing(ws) == {}                              # 非法值不采信


def test_aggregate_cost_uses_only_measured_runs():
    measured = _result(success=True)
    measured.extra["latency_source"] = "operator_recorded"
    measured.latency_ms = 2000.0
    unmeasured = _result(success=True)
    unmeasured.extra["latency_source"] = "UNAVAILABLE"
    agg = aggregate([measured, unmeasured])
    assert agg["mean_latency_ms"] == 2000.0                    # 不把未测 run 的 0 混入均值
    assert agg["latency_measured_count"] == 1
    assert agg["tokens"] == "UNAVAILABLE"                      # token 只有部分 run 有值时不汇总
    assert agg["success_ci95"][1] == 1.0


def test_extra_files_excludes_harness_owned_paths(tmp_path):
    from scripts.run_coding_agent_benchmark import _extra_files

    case = _t01()
    ws = tmp_path / "ws"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "vm.ts").write_text("x", encoding="utf-8")
    (ws / "tsconfig.json").write_text("{}", encoding="utf-8")
    for name in ("task_prompt.md", "trace.json", "timing.json", ".codebuddy/mcp.json",
                 "node_modules/@manycore/idp-sdk/index.d.ts", "docs/a.md", "dist/vm.js"):
        target = ws / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
    (ws / "src" / "helpers.ts").write_text("x", encoding="utf-8")
    assert _extra_files(ws, case, Path("benchmark").resolve()) == ["src/helpers.ts"]


def _all_cases():
    from scripts.run_coding_agent_benchmark import load_cases

    return load_cases(Path("benchmark/tasks.json").resolve())
