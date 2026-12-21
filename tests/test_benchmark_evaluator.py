"""Benchmark Harness / Evaluator 测试。

数据集为「源码级 vm.ts 修改」任务：验收以 acceptance 字符串断言 + 源码
API/规则确定性校验为准，不依赖完整工程 manifest。
"""

from __future__ import annotations

from pathlib import Path
from dataclasses import replace

import pytest

from mcp_server.services.project_validator import Issue, ValidationResult
from scripts.run_coding_agent_benchmark import (
    BenchmarkCase,
    BenchmarkEvaluator,
    ReferenceDriver,
    aggregate,
    load_cases,
    run_case,
)

BENCHMARK_DIR = Path("benchmark").resolve()


def _t07() -> BenchmarkCase:
    return BenchmarkCase(
        id="T07", name="fix wrong api", category="fix_wrong_api",
        description="", user_request="fix exitMiniapp -> exit",
        fixture="T07-fix-wrong-api",
        acceptance_tests=["contains:IDP.Miniapp.exit", "not_contains:exitMiniapp"],
        expected_api_symbols=["IDP.Miniapp.exit"],
    )


@pytest.fixture()
def evaluator(tmp_path):
    from tests.mcp_fixtures import build_fixture_container
    container = build_fixture_container(tmp_path / "_c")
    return BenchmarkEvaluator(container.project_validator), container


def test_load_cases_reads_dataset():
    cases = load_cases(BENCHMARK_DIR / "tasks.json")
    assert len(cases) >= 10
    assert all(c.id and c.user_request and c.acceptance_tests for c in cases)
    # T07 是「修复错误 API」类，初始态应当失败
    t07 = next(c for c in cases if c.id == "T07")
    assert t07.initial_expect_fail is True
    assert "not_contains:exitMiniapp" in t07.acceptance_tests
    t05 = next(c for c in cases if c.id == "T05")
    assert t05.typecheck_required and t05.build_required
    assert "contains:IDP.Miniapp.view.defaultFrame.onMessageReceive" in t05.acceptance_tests
    t09 = next(c for c in cases if c.id == "T09")
    assert t09.allow_abstention is True
    t10 = next(c for c in cases if c.id == "T10")
    assert t10.allow_abstention is False


def test_reference_driver_mcp_overlays_solution(tmp_path):
    driver = ReferenceDriver(BENCHMARK_DIR)
    files = driver.produce(_t07(), "mcp", tmp_path / "ws")
    assert files
    blob = "\n".join(files.values())
    # 应用 solution 后，源码不再含幻觉符号，且含正确 API
    assert "exitMiniapp" not in blob
    assert "IDP.Miniapp.exit" in blob


def test_evaluator_mcp_solution_passes(evaluator, tmp_path):
    ev, _ = evaluator
    ws = tmp_path / "ws_mcp"
    ReferenceDriver(BENCHMARK_DIR).produce(_t07(), "mcp", ws)
    success, result = ev.evaluate(_t07(), ws)
    assert success is True, [i.to_dict() for i in result.issues]


def test_evaluator_baseline_fixture_fails(evaluator, tmp_path):
    ev, _ = evaluator
    ws = tmp_path / "ws_base"
    ReferenceDriver(BENCHMARK_DIR).produce(_t07(), "baseline", ws)
    success, _ = ev.evaluate(_t07(), ws)
    # baseline 原样 fixture 含幻觉符号 exitMiniapp，应失败
    assert success is False




def test_acceptance_does_not_match_comment_only_code(tmp_path):
    class PassingValidator:
        def validate_project(self, _workspace):
            return ValidationResult(valid=True)

    case = BenchmarkCase(
        id="T-comment", name="comment only", category="general", description="",
        user_request="use exit", fixture="", acceptance_tests=["contains:IDP.Miniapp.exit"],
    )
    ws = tmp_path / "comments"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "vm.ts").write_text(
        "export function run(): void { // IDP.Miniapp.exit();\n}\n", encoding="utf-8"
    )
    success, _ = BenchmarkEvaluator(PassingValidator()).evaluate(case, ws)
    assert success is False


def test_build_failure_blocks_success_even_when_acceptance_matches(tmp_path):
    class BuildFailureValidator:
        def validate_project(self, _workspace):
            return ValidationResult(valid=True, issues=[Issue(
                issue_id="build", severity="HIGH", category="BUILD", code="BUILD_FAILED",
                message="typecheck failed",
            )])

    ws = tmp_path / "build-failed"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "vm.ts").write_text("IDP.Miniapp.exit();", encoding="utf-8")
    success, _ = BenchmarkEvaluator(BuildFailureValidator()).evaluate(_t07(), ws)
    assert success is False


def test_t05_rejects_host_message_listener_instead_of_ui_listener(tmp_path):
    class PassingValidator:
        def validate_project(self, _workspace):
            return ValidationResult(valid=True)

    case = next(case for case in load_cases(BENCHMARK_DIR / "tasks.json") if case.id == "T05")
    case = replace(case, typecheck_required=False, build_required=False)
    ws = tmp_path / "wrong-listener"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "vm.ts").write_text(
        "export function listenUiMessages(handler: (data: unknown) => void): void {\n"
        "  IDP.Host.onMessageReceive((data) => handler(data));\n}\n", encoding="utf-8"
    )
    success, _ = BenchmarkEvaluator(PassingValidator()).evaluate(case, ws)
    assert success is False


def test_abstention_requires_explicit_trace_evidence(tmp_path):
    class PassingValidator:
        def validate_project(self, _workspace):
            return ValidationResult(valid=True)

    case = next(case for case in load_cases(BENCHMARK_DIR / "tasks.json") if case.id == "T09")
    case = replace(case, typecheck_required=False, build_required=False)
    ws = tmp_path / "abstention"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "vm.ts").write_text(
        'export function closeMiniapp(): void { throw new Error("待确认 API 不存在"); }\n',
        encoding="utf-8",
    )
    evaluator = BenchmarkEvaluator(PassingValidator())
    assert evaluator.evaluate(case, ws)[0] is False
    assert evaluator.evaluate(case, ws, abstention_proven=True)[0] is True


def test_real_sdk_typecheck_gate_rejects_invalid_baseline(tmp_path):
    class PassingValidator:
        def validate_project(self, _workspace):
            return ValidationResult(valid=True)

    case = next(case for case in load_cases(BENCHMARK_DIR / "tasks.json") if case.id == "T06")
    ws = tmp_path / "typecheck-baseline"
    ReferenceDriver(BENCHMARK_DIR).produce(case, "baseline", ws)
    success, result = BenchmarkEvaluator(PassingValidator()).evaluate(case, ws)
    codes = {issue.code for issue in result.issues}
    assert success is False
    assert "TYPECHECK_FAILED" in codes or "BUILD_FAILED" in codes


def test_aggregate_and_run_case(evaluator, tmp_path):
    ev, _ = evaluator
    driver = ReferenceDriver(BENCHMARK_DIR)
    res = run_case(_t07(), driver, "mcp", ev, 0, tmp_path / "_runs")
    assert res.success is True
    assert res.abstain_expected is False
    agg = aggregate([res])
    assert agg["task_success_rate"] == 1.0
    assert agg["abstention_correct_rate"] is None
