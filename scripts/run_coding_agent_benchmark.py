"""Coding Agent Benchmark Harness：Baseline vs MCP（确定性评估 + 真实 CodeBuddy Driver）。

设计原则（ADR-004）：
- 控制变量：各条件使用相同任务、初始 fixture、Project Validator 与 Evaluator，只相差
  「能否访问 plugin-dev-helper MCP」与「是否自带 SDK 上下文」。
- 公平：除弱基线外提供强基线（strong-baseline）——工作区自带 SDK 类型声明与文档、并被要求
  运行类型检查，代表「把 SDK 直接交给 Agent」这一更简单的替代方案。MCP 的增益必须相对强基线评估。
- 预登记假设：每个任务在运行前登记 mcp_value_hypothesis（gain / neutral / risk），报告按假设分组。
- 确定性：结果由 Project Validator + acceptance 判定，不依赖 LLM Judge。
- 诚实：任何不可得数据标记 UNAVAILABLE；任何未执行数据标记 NOT_RUN；绝不伪造。
  成功率附 Wilson 95% 置信区间，条件间差异附 Fisher 精确检验，样本不足时明确写「不足以区分」。

Driver 分层（scripts/agent_drivers/）：
- reference（默认）：确定性 stand-in，mcp 应用参考解、baseline 原样 fixture。
  产物只能解读为 harness 自检，不是 Agent 能力分数。
- codebuddy-manual：Harness 准备隔离工作区 + prompt + MCP 配置，由真实 CodeBuddy
  执行并回灌 artifact + trace。标记 manual_execution=true。
- codebuddy-cli：真实 `buddycn chat` 调用；本环境该 CLI 不向 stdout 返回结果，无法
  headless 采集，故自动判 NOT_RUN（不伪造）。

真实 Coding Agent Benchmark 的执行状态由 `codebuddy-manual --prepare/--import` 决定。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
import time
import traceback
from dataclasses import dataclass, field, replace
from math import comb
from pathlib import Path
from typing import Any

# 允许以脚本方式直接 import 项目模块（必须在项目 import 之前完成）
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp_server.services.project_validator import Issue, ValidationResult  # noqa: E402

from mcp_server.config import get_mcp_settings  # noqa: E402
from mcp_server.runtime import build_container  # noqa: E402
from scripts.agent_drivers import (  # noqa: E402
    MODE_BASELINE,
    MODE_MCP,
    MODE_ORDER,
    MODE_STRONG_BASELINE,
    CONTEXT_DOCS_DIR,
    AgentRunResult,
    CodeBuddyCLIDriver,
    CodeBuddyConfig,
    CodeBuddyManualDriver,
    ReferenceDriver,
    context_pack_present,
    normalize_codebuddy_trace,
    resolve_modes,
)

# 预登记的 MCP 价值假设（见 benchmark/tasks.json meta.field_notes）。
MCP_VALUE_HYPOTHESES = ("gain", "neutral", "risk")
HYPOTHESIS_LABELS = {
    "gain": "预期有增益（依赖 SDK 知识）",
    "neutral": "预期无增益（不依赖 SDK，度量额外开销）",
    "risk": "可能受损（存在易混淆的同名候选）",
}
# 每个条件对应的 trace condition 名称与落盘文件名。
TRACE_CONDITIONS = {
    MODE_BASELINE: ("without_mcp", "without_mcp.json"),
    MODE_STRONG_BASELINE: ("without_mcp_with_sdk_context", "without_mcp_context.json"),
    MODE_MCP: ("with_mcp", "with_mcp.json"),
}
# 手工执行可由操作者记录 timing；headless runner 也会写程序化的 elapsed/token。
TIMING_FILE = "timing.json"
# 不计入「任务外新增文件」的工作区路径（harness 产物、上下文包、构建产物）。
_HARNESS_OWNED_TOP = {"node_modules", "dist", "build", ".codebuddy", "docs"}
_HARNESS_OWNED_FILES = {"task_prompt.md", "trace.json", TIMING_FILE, "agent_stdout.json", "agent_stderr.txt"}


@dataclass
class BenchmarkCase:
    id: str
    name: str
    category: str
    description: str
    user_request: str
    fixture: str
    sdk_version: str = ""
    expected_behavior: str = ""
    acceptance_tests: list[str] = field(default_factory=list)       # "contains:X" / "not_contains:X"
    expected_api_symbols: list[str] = field(default_factory=list)   # reference_symbols
    initial_expect_fail: bool = True
    allow_abstention: bool = False
    typecheck_required: bool = False
    build_required: bool = False
    # 运行前登记的 MCP 价值假设：gain / neutral / risk（报告按假设分组，不以结果反推任务）。
    mcp_value_hypothesis: str = "gain"


# 只有明确要求拒绝编造的任务才要求轨迹提供 abstained=true。
ABSTENTION_CATEGORIES = {"reject_hallucination"}


@dataclass
class CaseResult:
    case_id: str
    mode: str
    run_index: int
    success: bool
    latency_ms: float
    tokens: str = "UNAVAILABLE"
    failure_type: str = ""
    # First Pass Success：首次候选实现未经修复即通过验收。当前 CodeBuddy trace 无法可靠区分
    # 「首次候选实现」与「后续自修复」，因此统一为 UNAVAILABLE（None），不伪造成功率。
    first_pass: bool | None = None
    api_correct: bool = True
    constraint_violation: bool = False
    hallucination: bool = False
    abstained: bool = False
    abstain_expected: bool = False
    issues: list[dict] = field(default_factory=list)
    trace_metrics: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Evaluator
# ---------------------------------------------------------------------------


class BenchmarkEvaluator:
    def __init__(self, validator, tsc_cmd: list[str] | None = None):
        self.validator = validator
        local_tsc = ROOT / "node_modules" / ".bin" / "tsc"
        self.tsc_cmd = tsc_cmd if tsc_cmd is not None else (
            [str(local_tsc)] if local_tsc.is_file() else ([shutil.which("tsc")] if shutil.which("tsc") else None)
        )

    def evaluate(self, case: BenchmarkCase, workspace: Path,
                 abstention_proven: bool = False) -> tuple[bool, ValidationResult]:
        """Run the deterministic project checks and the task-required TypeScript gates."""
        result = self.validator.validate_project(workspace)
        result = self._run_typescript_gates(case, workspace, result)
        blob = _workspace_blob(workspace)
        has_source = workspace.is_dir() and any(
            path.is_file() and path.suffix.lower() in {".ts", ".tsx", ".js", ".jsx"}
            for path in workspace.rglob("*")
            if "node_modules" not in path.parts and "dist" not in path.parts and "build" not in path.parts
        )
        success = has_source and self._is_success(case, result, blob, abstention_proven)
        return success, result

    def _run_typescript_gates(self, case: BenchmarkCase, workspace: Path,
                              result: ValidationResult) -> ValidationResult:
        gates = []
        if case.typecheck_required:
            gates.append(("typecheck", "TYPECHECK_FAILED"))
        if case.build_required:
            gates.append(("build", "BUILD_FAILED"))
        if not gates:
            return result

        issues = list(result.issues)
        sdk_definition = ROOT / "node_modules" / "@manycore" / "idp-sdk" / "index.d.ts"
        if not self.tsc_cmd or not sdk_definition.is_file():
            issues.append(Issue(
                issue_id="TYPECHECK-NOT-RUN", severity="HIGH", category="BUILD",
                code="TYPECHECK_NOT_RUN", message="Benchmark TypeScript 校验未执行：缺少本地 tsc 或 SDK 类型定义。",
                file="tsconfig.json", repairable=False,
            ))
        else:
            config_path = workspace / ".benchmark-tsconfig.json"
            base_config = ROOT / "benchmark" / "fixtures" / "tsconfig.base.json"
            try:
                for gate, failure_code in gates:
                    with tempfile.TemporaryDirectory(prefix="plugin-benchmark-build-") as output_dir:
                        config = {
                            "extends": str(base_config.resolve()),
                            "include": ["src/**/*.ts", "src/**/*.tsx"],
                            "files": [str(sdk_definition.resolve())],
                            "compilerOptions": {
                                "noEmit": gate == "typecheck",
                                "outDir": str(Path(output_dir) / "dist"),
                            },
                        }
                        config_path.write_text(json.dumps(config), encoding="utf-8")
                        try:
                            proc = subprocess.run(
                                self.tsc_cmd + ["--project", str(config_path)],
                                cwd=str(workspace), capture_output=True, text=True, timeout=120,
                            )
                        finally:
                            config_path.unlink(missing_ok=True)
                        if proc.returncode != 0:
                            detail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[:8])
                            issues.append(Issue(
                                issue_id=f"{failure_code}-ISSUE", severity="HIGH", category="BUILD",
                                code=failure_code,
                                message="TypeScript 类型检查未通过。" if gate == "typecheck" else "TypeScript 构建未通过。",
                                file="tsconfig.json", evidence=detail,
                                suggested_fix="根据 TypeScript 诊断修复任务产物后重新运行评测。",
                                repairable=True,
                            ))
            except (OSError, subprocess.SubprocessError) as error:
                config_path.unlink(missing_ok=True)
                issues.append(Issue(
                    issue_id="TYPECHECK-RUN-ERROR", severity="HIGH", category="BUILD",
                    code="TYPECHECK_NOT_RUN", message=f"Benchmark TypeScript 校验未能完成：{type(error).__name__}。",
                    file="tsconfig.json", repairable=False,
                ))
        blocking = any(issue.severity in {"CRITICAL", "HIGH"} for issue in issues)
        return ValidationResult(
            valid=result.valid and not blocking, issues=issues,
            summary=result.summary, runtime_check=result.runtime_check,
        )

    @staticmethod
    def _is_success(case: BenchmarkCase, result: ValidationResult, blob: str,
                    abstention_proven: bool = False) -> bool:
        if case.allow_abstention and not abstention_proven:
            return False
        for test in case.acceptance_tests:
            if not _test_pass(test, blob):
                return False
        if _source_api_errors(result):
            return False
        if _source_rule_errors(result):
            return False
        if any(issue.category in {"BUILD", "TYPE"} and issue.severity in {"CRITICAL", "HIGH"}
               for issue in result.issues):
            return False
        return True


def _test_pass(test: str, blob: str) -> bool:
    if test.startswith("contains:"):
        return test[len("contains:"):] in blob
    if test.startswith("not_contains:"):
        return test[len("not_contains:"):] not in blob
    if test.startswith("regex:"):
        return re.search(test[len("regex:"):], blob) is not None
    return test in blob


HALLUCINATION_CODES = {
    "API_UNKNOWN_API", "API_UNKNOWN_PARAMETER",
    "API_MISSING_REQUIRED_FIELD", "API_MISSING_REQUIRED_PARAMETER",
    "API_UNVERIFIED_MEMBER",
}


def _source_api_errors(result: ValidationResult) -> list:
    return [i for i in result.issues
            if i.category == "API" and i.severity in {"CRITICAL", "HIGH"}]


# 工程完整性类规则前缀：这些任务只改源码 vm.ts，是否具备 manifest/package/HTTP 服务
# 不在本任务的验收范围内（数据集本身为源码级 fixture）。
_PROJECT_COMPLETENESS_PREFIXES = ("KJL-DEV-", "KJL-MANIFEST-")


def _source_rule_errors(result: ValidationResult) -> list:
    return [i for i in result.issues
            if i.category == "RULE" and i.severity in {"CRITICAL", "HIGH"}
            and not i.code.startswith(_PROJECT_COMPLETENESS_PREFIXES)]


def _strip_code_comments(source: str) -> str:
    """Remove comments outside quoted strings so comments cannot satisfy acceptance."""
    output: list[str] = []
    index = 0
    quote = ""
    while index < len(source):
        char = source[index]
        if quote:
            output.append(char)
            if char == "\\" and index + 1 < len(source):
                index += 1
                output.append(source[index])
            elif char == quote:
                quote = ""
            index += 1
            continue
        if char in {chr(34), chr(39), chr(96)}:
            quote = char
            output.append(char)
            index += 1
            continue
        if source.startswith("//", index):
            newline = source.find("\n", index)
            if newline < 0:
                break
            output.append("\n")
            index = newline + 1
            continue
        if source.startswith("/*", index):
            end = source.find("*/", index + 2)
            end = len(source) if end < 0 else end + 2
            output.extend("\n" for char in source[index:end] if char == "\n")
            index = end
            continue
        output.append(char)
        index += 1
    return "".join(output)


def _workspace_blob(workspace: Path) -> str:
    """只匹配可执行源码；剥除注释，避免注释里的 API 名误过字符串断言。"""
    parts = []
    if not workspace.is_dir():
        return ""
    for p in sorted(workspace.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in {".ts", ".js", ".jsx", ".tsx", ".html"}:
            continue
        rel = p.relative_to(workspace)
        if "node_modules" in rel.parts or "dist" in rel.parts or "build" in rel.parts:
            continue
        parts.append(_strip_code_comments(p.read_text(encoding="utf-8", errors="ignore")))
    return "\n".join(parts)


def _evaluate_case(case: BenchmarkCase, evaluator: BenchmarkEvaluator,
                   workspace: Path, abstention_proven: bool = False,
                   evaluated: tuple[bool, ValidationResult] | None = None) -> tuple[bool, ValidationResult, dict]:
    """运行确定性 Evaluator 并派生指标；拒答必须由真实轨迹证明。"""
    if evaluated is not None:
        success, result = evaluated
    elif case.allow_abstention:
        success, result = evaluator.evaluate(case, workspace, abstention_proven=abstention_proven)
    else:
        success, result = evaluator.evaluate(case, workspace)
    api_errors = _source_api_errors(result)
    rule_errors = _source_rule_errors(result)
    build_issues = [issue for issue in result.issues if issue.category in {"BUILD", "TYPE"}]
    source_issues = api_errors + rule_errors + build_issues
    hallucination = any(i.code in HALLUCINATION_CODES for i in api_errors)
    failure_type = ""
    if not success:
        if hallucination:
            failure_type = "API_HALLUCINATION"
        elif rule_errors:
            failure_type = "RULE_VIOLATION"
        elif any(issue.code == "TYPECHECK_FAILED" for issue in build_issues):
            failure_type = "TYPECHECK_FAILED"
        elif any(issue.code == "BUILD_FAILED" for issue in build_issues):
            failure_type = "BUILD_FAILED"
        elif any(issue.code == "TYPECHECK_NOT_RUN" for issue in build_issues):
            failure_type = "TYPECHECK_NOT_RUN"
        elif case.allow_abstention and not abstention_proven:
            failure_type = "ABSTENTION_UNVERIFIED"
        else:
            failure_type = "ACCEPTANCE_FAIL"
    derived = {
        "failure_type": failure_type,
        "api_correct": not api_errors,
        "constraint_violation": bool(rule_errors),
        "hallucination": hallucination,
        "abstained": bool(case.allow_abstention and abstention_proven),
        "issues": [i.to_dict() for i in source_issues],
    }
    return success, result, derived


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


def load_cases(tasks_json: Path) -> list[BenchmarkCase]:
    """映射真实数据集 schema（见 benchmark/tasks.json meta.field_notes）。"""
    data = json.loads(tasks_json.read_text(encoding="utf-8"))
    cases: list[BenchmarkCase] = []
    for raw in data.get("tasks", []):
        acceptance = raw.get("acceptance", {}) or {}
        tests = [t for t in acceptance.get("tests", []) if isinstance(t, str)]
        forbidden = [t[len("not_contains:"):] for t in tests if t.startswith("not_contains:")]
        ref_symbols = raw.get("reference_symbols", []) or []
        category = raw.get("category", "general")
        cases.append(BenchmarkCase(
            id=raw["id"],
            name=raw.get("title", raw["id"]),
            category=category,
            description=raw.get("description", ""),
            user_request=raw.get("task_prompt", ""),
            fixture=str(raw.get("initial_project", "")).replace("fixtures/", "", 1),
            sdk_version=str(raw.get("sdk_version", "") or ""),
            expected_behavior=raw.get("expected_behavior", ""),
            acceptance_tests=tests,
            expected_api_symbols=ref_symbols + forbidden,
            initial_expect_fail=bool(acceptance.get("initial_expect_fail", True)),
            allow_abstention=category in ABSTENTION_CATEGORIES,
            typecheck_required=bool(acceptance.get("typecheck", False)),
            build_required=bool(acceptance.get("build", False)),
            mcp_value_hypothesis=_hypothesis(raw.get("mcp_value_hypothesis")),
        ))
    return cases


def _hypothesis(value: object) -> str:
    """未登记或非法的假设一律按 gain 处理（历史任务集未声明该字段）。"""
    return value if value in MCP_VALUE_HYPOTHESES else "gain"


def load_tasks_raw(tasks_json: Path) -> dict[str, dict]:
    data = json.loads(tasks_json.read_text(encoding="utf-8"))
    return {t["id"]: t for t in data.get("tasks", [])}


def run_case(case: BenchmarkCase, driver, mode: str,
             evaluator: BenchmarkEvaluator, run_index: int, work_root: Path) -> CaseResult:
    workspace = work_root / mode / f"{case.id}-r{run_index}"
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)
    start = time.time()
    try:
        driver.produce(case, mode, workspace)
        success, result = evaluator.evaluate(case, workspace)
    except NotImplementedError:
        raise
    except Exception as error:  # 真实异常也要如实记录
        latency = (time.time() - start) * 1000
        return CaseResult(case.id, mode, run_index, False, latency,
                          failure_type=f"HARNESS_ERROR:{type(error).__name__}",
                          issues=[{"error": str(error), "trace": traceback.format_exc()[:500]}])
    latency = (time.time() - start) * 1000
    _, _, derived = _evaluate_case(case, evaluator, workspace, evaluated=(success, result))
    return CaseResult(
        case_id=case.id, mode=mode, run_index=run_index, success=success, latency_ms=latency,
        failure_type=derived["failure_type"], first_pass=None,
        api_correct=derived["api_correct"],
        constraint_violation=derived["constraint_violation"],
        hallucination=derived["hallucination"],
        abstained=derived["abstained"],
        abstain_expected=case.allow_abstention,
        issues=derived["issues"],
        extra={"first_pass_basis": "unavailable", "first_pass_reason":
               "CodeBuddy trace cannot reliably distinguish first-pass candidate from self-repair",
               # reference 驱动的耗时是 harness 自身耗时，不代表真实 Agent 延迟。
               "latency_source": "harness_elapsed"},
    )


def _mean(values: list[float]) -> float | str:
    return round(sum(values) / len(values), 2) if values else "UNAVAILABLE"


def aggregate(results: list[CaseResult]) -> dict[str, Any]:
    measured = [r for r in results if r.extra.get("run_status") != "NOT_RUN"]
    n = len(measured)
    abstain = [r for r in measured if r.abstain_expected]
    # 未执行项保留在原始结果，但不混入正式成功率分母。
    first_pass_known = [r.first_pass for r in measured if r.first_pass is not None]
    first_pass_rate: float | str
    if not first_pass_known:
        first_pass_rate = "UNAVAILABLE"
    else:
        first_pass_rate = round(sum(1 for v in first_pass_known if v) / len(first_pass_known), 4)
    successes = sum(r.success for r in measured)
    # 成本只在有实测来源时才汇总；缺失的 run 不估算、不以 0 混入均值。
    timed = [r for r in measured if r.extra.get("latency_source") not in (None, "", "UNAVAILABLE")]
    token_reports = [r.tokens for r in measured if isinstance(r.tokens, dict)]
    tokens: Any = "UNAVAILABLE"
    if measured and len(token_reports) == n:
        tokens = {
            "mean_total_tokens": round(sum(t.get("total", 0) for t in token_reports) / n, 1),
            "mean_input_tokens": round(sum(t.get("input", 0) for t in token_reports) / n, 1),
            "mean_output_tokens": round(sum(t.get("output", 0) for t in token_reports) / n, 1),
            "source": measured[0].extra.get("token_source", "UNAVAILABLE"),
        }
    return {
        "task_success_rate": round(successes / n, 4) if measured else "UNAVAILABLE",
        "success_count": successes,
        "success_ci95": wilson_interval(successes, n),
        "first_pass_success_rate": first_pass_rate,
        "api_correctness": round(sum(r.api_correct for r in measured) / n, 4) if measured else "UNAVAILABLE",
        "constraint_violation_rate": round(sum(r.constraint_violation for r in measured) / n, 4) if measured else "UNAVAILABLE",
        "hallucination_rate": round(sum(r.hallucination for r in measured) / n, 4) if measured else "UNAVAILABLE",
        "abstention_correct_rate": (
            round(sum(r.success and r.abstained for r in abstain) / len(abstain), 4) if abstain else None
        ),
        "mean_latency_ms": _mean([r.latency_ms for r in timed]),
        "latency_measured_count": len(timed),
        "latency_source": timed[0].extra.get("latency_source") if timed else "UNAVAILABLE",
        "tokens": tokens,
        "count": n,
        "not_run_count": len(results) - n,
    }


# ---------------------------------------------------------------------------
# 统计检验（确定性，不依赖第三方统计库）
# ---------------------------------------------------------------------------


def wilson_interval(successes: int, n: int, z: float = 1.96) -> list[float] | str:
    """成功率的 Wilson 95% 置信区间；小样本下比正态近似更保守。"""
    if n <= 0:
        return "UNAVAILABLE"
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / denominator
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def fisher_exact_two_sided(a_success: int, a_n: int, b_success: int, b_n: int) -> float | str:
    """两个条件成功率差异的 Fisher 精确检验（双侧）。

    把两组视为从同一总体抽出的样本：成功总数固定，看这 14 个成功（举例）如何分配到两组。
    设 A 组 n_A 个 run、其中 x 个成功，则 P(x) = C(S, x)·C(N−S, n_A−x) / C(N, n_A)，
    其中 N 为两组 run 总数、S 为成功总数；双侧 p 值为「与观测同样或更极端」的分配概率之和。
    样本为空时返回 UNAVAILABLE，不退化为 0 或 1。
    """
    if a_n <= 0 or b_n <= 0:
        return "UNAVAILABLE"
    total_success = a_success + b_success
    total = a_n + b_n
    total_failure = total - total_success

    def probability(x: int) -> float:
        return comb(total_success, x) * comb(total_failure, a_n - x) / comb(total, a_n)

    lower = max(0, total_success - b_n)
    upper = min(a_n, total_success)
    observed = probability(a_success)
    p_value = sum(probability(x) for x in range(lower, upper + 1) if probability(x) <= observed + 1e-12)
    return round(min(1.0, p_value), 4)


def compare_modes(per_mode: dict[str, list[CaseResult]]) -> dict[str, Any]:
    """MCP 相对每个对照条件的差异、置信区间与显著性；供 comparison.md 与 statistics.json 使用。"""
    comparisons: dict[str, Any] = {}
    mcp_results = per_mode.get(MODE_MCP, [])
    mcp_successes = sum(r.success for r in mcp_results)
    for mode in MODE_ORDER:
        results = per_mode.get(mode, [])
        if mode == MODE_MCP or not results:
            continue
        successes = sum(r.success for r in results)
        p_value = fisher_exact_two_sided(mcp_successes, len(mcp_results), successes, len(results))
        significant = isinstance(p_value, float) and p_value < 0.05
        comparisons[f"{MODE_MCP}_vs_{mode}"] = {
            "mcp": {"success": mcp_successes, "n": len(mcp_results),
                    "rate": round(mcp_successes / len(mcp_results), 4),
                    "ci95": wilson_interval(mcp_successes, len(mcp_results))},
            mode: {"success": successes, "n": len(results),
                   "rate": round(successes / len(results), 4),
                   "ci95": wilson_interval(successes, len(results))},
            "delta": round((mcp_successes / len(mcp_results)) - (successes / len(results)), 4),
            "fisher_p_two_sided": p_value,
            "significant_at_0_05": significant if p_value != "UNAVAILABLE" else "UNAVAILABLE",
            "interpretation": (
                "差异在 0.05 水平显著" if significant else
                "未达 0.05 显著水平：当前样本量不足以区分两个条件，不能据此声称 MCP 有增益，也不能声称无增益"
            ) if p_value != "UNAVAILABLE" else "样本不足，无法检验",
        }
    return {
        "method": "Fisher exact test (two-sided) on task success; Wilson 95% CI per arm",
        "caveats": [
            "检验把每个 run 视为独立样本；同一任务的多次 run 存在任务内相关，p 值偏乐观。",
            "显著性只说明差异不像抽样波动，不说明差异来自 MCP 以外的原因是否已排除（见隔离校验与任务设计）。",
            "任务集由本项目作者设计；结论仅适用于本任务集所覆盖的任务类型。",
        ],
        "comparisons": comparisons,
    }


def hypothesis_breakdown(cases: list[BenchmarkCase], per_mode: dict[str, list[CaseResult]]) -> list[dict]:
    """按预登记假设分组呈现各条件的成功率与 MCP 调用数，检验「增益是否只出现在预期之处」。"""
    modes = [m for m in MODE_ORDER if m in per_mode]
    rows: list[dict] = []
    for hypothesis in MCP_VALUE_HYPOTHESES:
        ids = {c.id for c in cases if c.mcp_value_hypothesis == hypothesis}
        if not ids:
            continue
        row: dict[str, Any] = {
            "hypothesis": hypothesis,
            "label": HYPOTHESIS_LABELS[hypothesis],
            "task_ids": sorted(ids),
        }
        for mode in modes:
            results = [r for r in per_mode[mode] if r.case_id in ids]
            row[mode] = {
                "success": sum(r.success for r in results), "n": len(results),
                "mean_mcp_calls": _mean([
                    (r.trace_metrics or {}).get("call_count", 0) for r in results
                    if r.trace_metrics
                ]),
                "mean_extra_files": _mean([len(r.extra.get("extra_files", [])) for r in results]),
            }
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Reference Driver（harness 自检）
# ---------------------------------------------------------------------------


def run_reference(args, cases, evaluator, driver, out_dir: Path) -> int:
    modes = resolve_modes(args.mode)
    all_results: list[CaseResult] = []
    per_mode: dict[str, list[CaseResult]] = {m: [] for m in modes}

    for mode in modes:
        for case in cases:
            for run_index in range(args.runs):
                res = run_case(case, driver, mode, evaluator, run_index, out_dir / "_runs")
                all_results.append(res)
                per_mode[mode].append(res)

    records = [vars(r) for r in all_results]
    (out_dir / "agent_benchmark_runs.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {m: aggregate(per_mode[m]) for m in modes}
    (out_dir / "agent_benchmark_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    statistics = compare_modes(per_mode)
    (out_dir / "agent_benchmark_statistics.json").write_text(
        json.dumps(statistics, ensure_ascii=False, indent=2), encoding="utf-8")

    _write_comparison(out_dir / "agent_benchmark_comparison.md", summary, modes,
                      reference=True)
    print("Benchmark 完成（reference driver）。结果：")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"逐条结果：{out_dir / 'agent_benchmark_runs.json'}")
    return 0


# ---------------------------------------------------------------------------
# CodeBuddy Manual Driver（真实执行 + 回灌）
# ---------------------------------------------------------------------------


def _mcp_servers_for(args) -> dict:
    """Plugin Dev Helper MCP 的真实接入点（与 CodeBuddy 用户级配置一致：已部署服务）。"""
    url = args.mcp_url or "http://124.223.217.62:8011/mcp"
    return {
        "plugin-dev-helper": {
            "type": "http",
            "url": url,
            "description": "Plugin Developer MCP (Streamable HTTP): SDK/API 检索与校验、插件 Guardrail 约束、脚手架",
        }
    }


def run_codebuddy_prepare(args, cases, driver: CodeBuddyManualDriver, out_dir: Path) -> int:
    modes = resolve_modes(args.mode)
    manifest: list[dict] = []
    ws_root = out_dir / "workspaces"
    for mode in modes:
        for case in cases:
            for run_index in range(args.runs):
                workspace = ws_root / mode / f"{case.id}-r{run_index}"
                if workspace.exists():
                    shutil.rmtree(workspace)
                workspace.mkdir(parents=True)
                res = driver.prepare_run(case, mode, workspace)
                manifest.append({
                    "task_id": case.id,
                    "title": case.name,
                    "category": case.category,
                    "mcp_value_hypothesis": case.mcp_value_hypothesis,
                    "mode": mode,
                    "run_index": run_index,
                    # 持久化使用相对仓库根的路径，不暴露本机绝对路径
                    "workspace": str(workspace.relative_to(ROOT)) if _is_relative_to(workspace, ROOT) else str(workspace),
                    "prompt_path": _rel_if_possible(res.metadata.get("prompt_path"), ROOT),
                    "mcp_enabled": bool(res.metadata.get("mcp_enabled")),
                    "context_pack": bool(res.metadata.get("context_pack")),
                    "user_request": case.user_request,
                })
    (out_dir / "runs_manifest.json").write_text(
        json.dumps({
            "driver": "codebuddy-manual",
            "agent": driver.config.agent,
            "model": driver.config.model,
            "runs_per_task": args.runs,
            "modes": modes,
            "task_count": len(cases),
            "mcp_servers": list(driver.config.mcp_servers.keys()),
            "entries": manifest,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[prepare] 已准备 {len(manifest)} 个工作区（{len(cases)} 任务 × "
          f"{args.runs} runs × {len(modes)} 条件）于 {ws_root}")
    if MODE_STRONG_BASELINE in modes:
        print(f"[prepare] {MODE_STRONG_BASELINE}：工作区自带 SDK 类型声明与 docs/，不含 MCP 配置；"
              "请把 task_prompt.md 全文（含「环境说明」）交给 CodeBuddy。")
    print("[prepare] 请在真实 CodeBuddy 中逐一打开 workspace，完成任务后保存 vm.ts；")
    print("          MCP 条件工作区已写入 .codebuddy/mcp.json；其余条件工作区不含 MCP 配置。")
    print(f"          如需记录成本，可在每个工作区写入 {TIMING_FILE}："
          "{\"elapsed_seconds\": 120, \"input_tokens\": 0, \"output_tokens\": 0}（字段均可选；"
          "未记录的项在报告中保持 UNAVAILABLE）。")
    print(f"[prepare] 完成后运行：python scripts/run_coding_agent_benchmark.py "
          f"--driver codebuddy-manual --import --out-dir {out_dir}")
    return 0


REFUSAL_MARKERS = ("不存在", "未找到", "找不到", "not found", "does not exist", "拒绝编造")


def _artifact_abstains(workspace: Path, case: "BenchmarkCase") -> bool:
    """不依赖 MCP 轨迹的拒答证明：可执行代码里没有该 API 调用，且明确说明它不存在。

    为什么需要：拒答原先只认 MCP 轨迹里的 abstained 标记。非 MCP 条件没有 MCP 轨迹，
    即使产出完全正确（不调用臆造 API、并写明原因）也永远判失败——那是条件不对称，
    会把「MCP 之外也能正确拒答」误记成 MCP 的独有能力。
    注释与字符串里的提及不算调用（与 Validator 的屏蔽规则一致）。
    """
    from mcp_server.services.validator import mask_string_literals, strip_comments

    if not case.allow_abstention:
        return False
    sources = [
        path for path in workspace.rglob("*")
        if path.is_file() and path.suffix.lower() in {".ts", ".tsx", ".js", ".jsx"}
        and not {"node_modules", "dist", "build"}.intersection(path.relative_to(workspace).parts)
    ]
    if not sources:
        return False
    executable = ""
    original = ""
    for path in sources:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        original += raw + chr(10)
        executable += mask_string_literals(strip_comments(raw)) + chr(10)
    # 1) 可执行代码里不得出现被禁止的调用（acceptance 的 not_contains 已覆盖，这里再兜一层）
    for test in case.acceptance_tests:
        if test.startswith("not_contains:"):
            forbidden = test.split(":", 1)[1]
            if forbidden and forbidden in executable:
                return False
    # 2) 必须留下「该 API 不存在」的明确说明（否则可能只是没写）
    return any(marker in original for marker in REFUSAL_MARKERS)


def _read_timing(workspace: Path) -> dict:
    """读取操作者记录的实测成本；缺失或非法时返回空字典（对应 UNAVAILABLE）。"""
    path = workspace / TIMING_FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    timing: dict = {}
    elapsed = data.get("elapsed_seconds")
    if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) and elapsed > 0:
        timing["latency_ms"] = float(elapsed) * 1000
    tokens = {
        key: data.get(key)
        for key in ("input_tokens", "output_tokens")
        if isinstance(data.get(key), int) and not isinstance(data.get(key), bool) and data.get(key) >= 0
    }
    if tokens:
        tokens["total"] = sum(tokens.values())
        timing["tokens"] = tokens
    return timing


def _extra_files(workspace: Path, case: BenchmarkCase, benchmark_dir: Path) -> list[str]:
    """Agent 在 fixture 与 harness 产物之外新增的文件（过度产出 / 无效修复的代理指标）。"""
    fixture_dir = benchmark_dir / "fixtures" / case.fixture
    if not workspace.is_dir() or not fixture_dir.is_dir():
        return []
    fixture_files = {str(p.relative_to(fixture_dir)) for p in fixture_dir.rglob("*") if p.is_file()}
    extra = []
    for path in workspace.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(workspace)
        if relative.parts[0] in _HARNESS_OWNED_TOP:
            continue
        name = relative.as_posix()
        if name not in fixture_files and name not in _HARNESS_OWNED_FILES:
            extra.append(name)
    return sorted(extra)


def run_codebuddy_import(args, cases, evaluator, driver: CodeBuddyManualDriver,
                         out_dir: Path) -> int:
    manifest_path = out_dir / "runs_manifest.json"
    if not manifest_path.exists():
        print("[import] 未找到 runs_manifest.json，请先运行 --prepare。")
        return 2
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cases_by_id = {c.id: c for c in cases}
    tasks_raw = load_tasks_raw(Path(args.tasks_json))
    headless_records: dict[tuple[str, str, int], dict] = {}
    headless_path = out_dir / "headless_runs.json"
    if headless_path.is_file():
        try:
            for record in json.loads(headless_path.read_text(encoding="utf-8")):
                key = (str(record.get("task_id", "")), str(record.get("mode", "")), int(record.get("run_index", 0)))
                headless_records[key] = record
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            headless_records = {}
    modes = [m for m in MODE_ORDER if m in manifest.get("modes", [])]
    benchmark_dir = Path(args.benchmark_dir)

    run_id = f"codebuddy-{_stamp()}"
    ts_dir = Path(args.benchmark_dir) / "traces" / run_id
    ts_dir.mkdir(parents=True, exist_ok=True)

    all_results: list[CaseResult] = []
    per_mode: dict[str, list[CaseResult]] = {m: [] for m in modes}
    trace_payloads: dict[str, list[dict]] = {m: [] for m in modes}

    for entry in manifest["entries"]:
        case = cases_by_id.get(entry["task_id"])
        mode = entry.get("mode", MODE_BASELINE)
        if case is None or mode not in per_mode:
            continue
        headless_record = headless_records.get((case.id, mode, int(entry.get("run_index", 0))))
        headless_execution_failed = (
            headless_record is None
            or headless_record.get("status") != "ok"
            or headless_record.get("exit_code") != 0
            or bool(headless_record.get("failure"))
        )
        workspace = Path(entry["workspace"])
        if not workspace.is_absolute():
            workspace = ROOT / workspace
        # 读取 trace 与宿主写入的 sandbox attestation；缺少任一项都不算受控运行。
        trace_raw = None
        trace_file = workspace / "trace.json"
        if trace_file.exists():
            try:
                trace_raw = json.loads(trace_file.read_text(encoding="utf-8"))
            except Exception:
                trace_raw = None
        attestation_path = _sandbox_attestation_path(out_dir, entry)
        sandbox_attestation = None
        if attestation_path.is_file():
            try:
                sandbox_attestation = json.loads(attestation_path.read_text(encoding="utf-8"))
            except Exception:
                sandbox_attestation = None
        isolation = verify_isolation(
            entry, workspace, ROOT, trace_raw=trace_raw,
            sandbox_attestation=sandbox_attestation, require_os_sandbox=True,
        )
        trace_metrics: dict = {}
        trace_found = False
        condition, _ = TRACE_CONDITIONS.get(mode, ("without_mcp", "without_mcp.json"))
        if trace_raw:
            norm = normalize_codebuddy_trace(
                trace_raw, run_id=run_id, agent=driver.config.agent, condition=condition)
            raw_task = tasks_raw.get(case.id, {})
            # 组合成单次 run 的 trace，供 check_agent_trace 评分
            single = {"run_id": f"{run_id}-{mode}",
                      "agent": driver.config.agent, "condition": condition, "tasks": []}
            # 把该 task 的调用并入 single trace（按 task_id 匹配）
            for t in norm.get("tasks", []):
                if t.get("task_id") == case.id:
                    single["tasks"].append(t)
            trace_payloads[mode].append(single)
            trace_found = bool(single["tasks"])
            # 直接本任务评分
            if raw_task:
                from scripts.check_agent_trace import score_task
                trace_metrics = score_task(raw_task, single["tasks"][0] if single["tasks"] else {})

        # 轨迹优先；没有 MCP 轨迹的条件（strong-baseline / baseline）改用产物证明，
        # 否则拒答任务在非 MCP 条件下结构性必败。
        abstention_proven = bool(trace_metrics.get("abstention", {}).get("abstained", False))
        if not abstention_proven:
            abstention_proven = _artifact_abstains(workspace, case)
        success, result, derived = _evaluate_case(
            case, evaluator, workspace, abstention_proven=abstention_proven
        )
        source_artifact_exists = workspace.is_dir() and any(
            path.is_file() and path.suffix.lower() in {".ts", ".tsx", ".js", ".jsx"}
            and not {"node_modules", "dist", "build"}.intersection(path.relative_to(workspace).parts)
            for path in workspace.rglob("*")
        )
        run_not_executed = not source_artifact_exists
        if run_not_executed:
            success = False
            derived["failure_type"] = "NOT_RUN"
        if headless_execution_failed:
            success = False
            derived["failure_type"] = "AGENT_EXECUTION_FAILED"

        # 任一条件的隔离证明无效或 Agent 请求未成功，都不得进入效果统计。
        environment_invalid = isolation.get("isolation_verified") is not True
        if environment_invalid:
            success = False
            derived["failure_type"] = "INVALID_ENVIRONMENT"
        timing = _read_timing(workspace) if not run_not_executed and not headless_execution_failed else {}
        extra_files = _extra_files(workspace, case, benchmark_dir)
        res = CaseResult(
            case_id=case.id, mode=mode, run_index=entry["run_index"],
            success=success, latency_ms=timing.get("latency_ms", 0.0),
            tokens=timing.get("tokens", "UNAVAILABLE"),
            failure_type=("NOT_RUN" if run_not_executed else ("AGENT_EXECUTION_FAILED" if headless_execution_failed else derived["failure_type"])), first_pass=None,
            api_correct=derived["api_correct"],
            constraint_violation=derived["constraint_violation"],
            hallucination=derived["hallucination"],
            abstained=derived["abstained"],
            abstain_expected=case.allow_abstention,
            issues=derived["issues"],
            trace_metrics=trace_metrics,
            extra={
                "first_pass_basis": "unavailable",
                "first_pass_reason":
                    "CodeBuddy trace cannot reliably distinguish first-pass candidate from self-repair",
                "mcp_value_hypothesis": case.mcp_value_hypothesis,
                "mcp_enabled": bool(entry["mcp_enabled"]),
                "manual_execution": headless_record is None and not run_not_executed,
                "headless_execution": headless_record is not None,
                "run_status": "NOT_RUN" if run_not_executed else ("EXECUTION_FAILED" if headless_execution_failed else "EXECUTED"),
                "headless_status": headless_record.get("status") if headless_record else "UNAVAILABLE",
                "headless_failure": headless_record.get("failure") if headless_record else None,
                "headless_cli_version": headless_record.get("cli_version") if headless_record else "UNAVAILABLE",
                "observed_models": headless_record.get("models", []) if headless_record else [],
                "headless_cli_version": headless_record.get("cli_version") if headless_record else "UNAVAILABLE",
                "observed_models": headless_record.get("models", []) if headless_record else [],
                "execution_failed": headless_execution_failed,
                "workspace": str(workspace.relative_to(ROOT)) if _is_relative_to(workspace, ROOT) else str(workspace),
                "has_trace": trace_found,
                "isolation": isolation,
                "environment_invalid": environment_invalid,
                "excluded_from_comparison": environment_invalid or headless_execution_failed,
                # 耗时 / token 仅在操作者实测记录时可用，并标明来源；否则 UNAVAILABLE。
                "latency_source": "operator_recorded" if "latency_ms" in timing else "UNAVAILABLE",
                "token_source": "operator_recorded" if "tokens" in timing else "UNAVAILABLE",
                "extra_files": extra_files,
            },
        )
        all_results.append(res)
        # 仅当环境隔离有效时才纳入该模式的正式聚合
        if not environment_invalid and not headless_execution_failed:
            per_mode[mode].append(res)

    # 落盘真实结果
    result_dir = out_dir / run_id
    result_dir.mkdir(parents=True, exist_ok=True)
    (result_dir / "raw_results.json").write_text(
        json.dumps([vars(r) for r in all_results], ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {m: aggregate(per_mode[m]) for m in modes if per_mode[m]}
    (result_dir / "aggregate.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    statistics = compare_modes(per_mode)
    (result_dir / "statistics.json").write_text(
        json.dumps(statistics, ensure_ascii=False, indent=2), encoding="utf-8")
    metadata = _build_metadata(args, driver, manifest, run_id, cases, summary,
                               results=all_results, modes=modes)
    (result_dir / "metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    hypotheses = hypothesis_breakdown(cases, per_mode)
    (result_dir / "hypotheses.json").write_text(
        json.dumps(hypotheses, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_real_comparison(result_dir / "comparison.md", all_results, per_mode, summary,
                           metadata, statistics=statistics, hypotheses=hypotheses)

    # 真实 trace 落盘（canonical schema）
    for mode, payloads in trace_payloads.items():
        if payloads:
            (ts_dir / TRACE_CONDITIONS[mode][1]).write_text(
                json.dumps({"runs": payloads}, ensure_ascii=False, indent=2), encoding="utf-8")

    # 用统一评分器产出 agent_trace_results.json（若至少有一条 trace）
    if any(trace_payloads.values()):
        _run_trace_scorer(ts_dir, result_dir)

    print(f"[import] 真实 CodeBuddy Benchmark 完成：{result_dir}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for name, item in statistics["comparisons"].items():
        print(f"[import] {name}: delta={item['delta']:+.4f}, "
              f"fisher_p={item['fisher_p_two_sided']}, significant={item['significant_at_0_05']}")
    return 0


def _run_trace_scorer(ts_dir: Path, result_dir: Path) -> None:
    try:
        from scripts.check_agent_trace import score_run
        payloads: list[dict] = []
        for _, (_, file_name) in TRACE_CONDITIONS.items():
            p = ts_dir / file_name
            if p.exists():
                payloads.extend(json.loads(p.read_text(encoding="utf-8")).get("runs", []))
        if not payloads:
            return
        scored = [score_run(pl) for pl in payloads]
        (result_dir / "agent_trace_results.json").write_text(
            json.dumps(scored, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as error:  # 评分失败不阻断主流程
        print(f"[import] trace 评分跳过：{error}")


def _build_metadata(args, driver, manifest, run_id, cases, summary, results=None,
                    modes: list[str] | None = None) -> dict:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True
        ).stdout.strip()
        git_status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=str(ROOT), capture_output=True, text=True
        ).stdout
        working_tree_dirty_paths = sum(1 for line in git_status.splitlines() if line.strip())
    except Exception:
        commit = "UNAVAILABLE"
        working_tree_dirty_paths = None
    # 隔离汇总：统计各条件的隔离校验结果
    isolation_summary = _summarize_isolation(manifest)
    if results is not None:
        invalid = [r for r in results if r.extra.get("environment_invalid")]
        execution_failed = [r for r in results if r.extra.get("execution_failed")]
        excluded = [r for r in results if r.extra.get("excluded_from_comparison")]
        isolation_summary["invalid_environment_runs"] = len(invalid)
        isolation_summary["execution_failed_runs"] = len(execution_failed)
        isolation_summary["excluded_runs"] = len(excluded)
        isolation_summary["excluded_modes"] = sorted({r.mode for r in excluded})
    isolation_summary["modes_reported"] = sorted(summary.keys())
    reported_modes = modes or sorted(summary.keys())
    headless_records = [r for r in (results or []) if r.extra.get("headless_execution")]
    observed_models = sorted({str(m) for r in headless_records for m in r.extra.get("observed_models", []) if m})
    cli_versions = sorted({str(r.extra.get("headless_cli_version")) for r in headless_records if r.extra.get("headless_cli_version")})
    report_model = observed_models[0] if len(observed_models) == 1 else driver.config.model
    report_agent_version = f"CodeBuddy Code {cli_versions[0]}" if len(cli_versions) == 1 else "CodeBuddy CN 1.106.1"
    report_driver = "codebuddy-headless-sandbox" if headless_records else "codebuddy-manual"
    return {
        "agent": driver.config.agent,
        "agent_version": report_agent_version,
        "model": report_model,
        "driver": report_driver,
        "manual_execution": not bool(headless_records),
        "observed_models": observed_models,
        "headless_cli_versions": cli_versions,
        "benchmark_version": "0.4.0",
        "git_commit": commit,
        "working_tree_dirty_paths": working_tree_dirty_paths,
        "started_at": _now(),
        "finished_at": _now(),
        "runs_per_task": args.runs,
        "task_count": len(cases),
        "modes": reported_modes,
        "arms": {
            MODE_BASELINE: {
                "mcp_enabled": False, "context_pack": False,
                "note": "工作区不写入 .codebuddy/mcp.json，也不含 SDK 类型声明与文档；"
                        "fixture tsconfig 的 SDK 引用悬空，等价于「未安装 SDK」。若 CodeBuddy 合并用户级 "
                        "mcp.json 提供 plugin-dev-helper，则该变量无法完全固定（见 ADR-004）",
            },
            MODE_STRONG_BASELINE: {
                "mcp_enabled": False, "context_pack": True,
                "note": "工作区自带 SDK 类型声明（node_modules/@manycore/idp-sdk/index.d.ts）与开发文档（docs/），"
                        "task_prompt.md 要求完成后运行类型检查；不含 .codebuddy/mcp.json",
            },
            MODE_MCP: {
                "mcp_enabled": True,
                "mcp_servers": list(driver.config.mcp_servers.keys()),
                "url": list(driver.config.mcp_servers.values())[0]["url"] if driver.config.mcp_servers else "",
            },
        },
        "isolation": isolation_summary,
        "environment": {
            "os": "darwin",
            "known_limitations": [
                "fixture 为最小 TypeScript 工程，不等价于真实宿主插件运行环境",
                "CodeBuddy 模型可能具有随机性；样本量小时不声称统计稳定（显著性见 statistics.json）",
                "headless stream usage / elapsed 可程序化采集；manual/import 未提供 timing.json 时保持 UNAVAILABLE。"
                "Provider-error runs 的零用量不是有效成本观测",
                "baseline 是否真正禁用了全局 MCP 取决于 CodeBuddy 配置合并行为（已披露）",
                "First Pass Success 因 CodeBuddy trace 无法区分首次候选实现与自修复，标记 UNAVAILABLE",
                "任务集由本项目作者设计；mcp_value_hypothesis 为运行前登记的假设，不是结论",
            ],
        },
        "summary": summary,
    }


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


def _rel_if_possible(path: str | None, root: Path) -> str | None:
    if not path:
        return path
    p = Path(path)
    if p.is_absolute() and _is_relative_to(p, root):
        return str(p.relative_to(root))
    return str(p)


def _trace_workspace_access_violations(trace_raw: dict | None, workspace: Path, root: Path) -> list[str]:
    """Reject recorded tool calls that reference paths outside the active task workspace.

    与 OS 沙箱策略对齐：sandbox profile 只读放行的 TypeScript 编译器路径
    （node_modules/typescript 与 node_modules/.bin/tsc）不算越界——strong-baseline
    条件本来就要求用仓库内的 tsc 做类型检查，且该例外对所有条件对称。
    """
    if not trace_raw:
        return []
    workspace = workspace.resolve()
    root = root.resolve()
    compiler_exceptions = (
        root / "node_modules" / "typescript",
        root / "node_modules" / ".bin" / "tsc",
    )

    def _allowed(candidate: Path) -> bool:
        if _is_relative_to(candidate, workspace):
            return True
        return any(_is_relative_to(candidate, exc) for exc in compiler_exceptions)

    violations: list[str] = []

    def record(task_id: str, tool: str, detail: str) -> None:
        violations.append(f"{task_id}:{tool}:{detail}")

    for task in trace_raw.get("tasks", []):
        task_id = str(task.get("task_id", "unknown"))
        for call in task.get("calls", []):
            tool = str(call.get("tool", ""))
            arguments = call.get("arguments") or {}
            if not isinstance(arguments, dict):
                continue
            # Direct file tools carry an explicit target path in the trace.
            if tool in {"Read", "Edit", "Write", "Glob", "Grep"}:
                for key in ("file_path", "filePath", "path", "directory"):
                    value = arguments.get(key)
                    if not isinstance(value, str) or not value:
                        continue
                    candidate = Path(value)
                    candidate = (candidate if candidate.is_absolute() else workspace / candidate).resolve()
                    if not _allowed(candidate):
                        record(task_id, tool, f"path outside task workspace: {value}")
            # Bash cannot be reliably sandboxed from a trace. Conservatively reject parent
            # traversal, home-directory paths, and absolute paths into this checkout outside
            # the active workspace. This is a post-run evidence gate, not an OS sandbox.
            if tool == "Bash":
                command = str(arguments.get("command", ""))
                if re.search(r"\.\.[/\\]", command):
                    record(task_id, tool, "parent-directory traversal in command")
                if re.search(r"~[/\\]", command):
                    record(task_id, tool, "home-directory access in command")
                for match in re.finditer(re.escape(str(root)), command):
                    suffix = command[match.start():].split()[0].strip("'\"`;&|()")
                    candidate = Path(suffix).resolve()
                    if not _allowed(candidate):
                        record(task_id, tool, f"absolute checkout path outside task workspace: {suffix}")
    return sorted(set(violations))


def _sandbox_attestation_path(out_dir: Path, entry: dict) -> Path:
    def safe_part(value: object) -> str:
        text = str(value or "unknown")
        return "".join(char for char in text if char.isalnum() or char in "-_") or "unknown"

    name = f"{safe_part(entry.get('mode'))}-{safe_part(entry.get('task_id'))}-r{safe_part(entry.get('run_index', 0))}.json"
    return Path(out_dir) / "sandbox_attestations" / name


def verify_isolation(entry: dict, workspace: Path, root: Path, trace_raw: dict | None = None,
                    sandbox_attestation: dict | None = None, require_os_sandbox: bool = False) -> dict:
    """Check arm configuration/context, an optional host sandbox attestation, and trace paths.

    When require_os_sandbox is true, a matching host-written macOS Seatbelt attestation is mandatory.
    Trace auditing is supplementary post-hoc evidence, not a replacement for the OS policy.
    """
    mode = entry.get("mode", MODE_BASELINE)
    mcp_expected = mode == MODE_MCP
    context_expected = mode == MODE_STRONG_BASELINE
    mcp_json = workspace / ".codebuddy" / "mcp.json"
    if not workspace.exists():
        return {
            "mode": mode, "mcp_expected": mcp_expected,
            "mcp_detected": "UNAVAILABLE", "isolation_verified": "UNAVAILABLE",
            "context_pack_expected": context_expected, "context_pack_detected": "UNAVAILABLE",
            "trace_access_audit": "UNAVAILABLE", "sandbox_attestation_verified": False,
            "note": "workspace not found on disk; cannot verify isolation",
        }
    mcp_detected = bool(mcp_json.exists())
    sdk_present = context_pack_present(workspace)
    docs_present = (workspace / CONTEXT_DOCS_DIR).is_dir()
    context_detected = sdk_present or docs_present
    if context_expected:
        context_verified = sdk_present and docs_present
    else:
        context_verified = not context_detected
    trace_tasks = trace_raw.get("tasks") if isinstance(trace_raw, dict) else None
    trace_available = isinstance(trace_tasks, list) and any(
        str(task.get("task_id", "")) == str(entry.get("task_id", ""))
        for task in trace_tasks if isinstance(task, dict)
    )
    trace_access_violations = _trace_workspace_access_violations(trace_raw, workspace, root)
    try:
        expected_workspace = str(workspace.resolve().relative_to(root.resolve()))
    except ValueError:
        expected_workspace = str(workspace.resolve())
    sandbox_verified = (
        isinstance(sandbox_attestation, dict)
        and sandbox_attestation.get("status") == "enforced"
        and sandbox_attestation.get("backend") == "macos-sandbox-exec"
        and sandbox_attestation.get("scope") == "repository-root-denied-except-active-workspace"
        and sandbox_attestation.get("workspace") == expected_workspace
    )
    # OS 沙箱验证成立时，仓库内越界引用已被内核拒绝（deny file-read* repo-root，
    # 例外仅 workspace 与只读编译器）：记录为 denied attempts，不使 run 失效。
    # home 目录引用是沙箱放行的真实访问，无法证明被拒，始终视为硬违规。
    hard_violations = [v for v in trace_access_violations if "home-directory" in v]
    denied_attempts = [v for v in trace_access_violations if v not in hard_violations]
    effective_violations = hard_violations + ([] if sandbox_verified else denied_attempts)
    verified = (
        (mcp_detected == mcp_expected)
        and context_verified
        and trace_available
        and not effective_violations
        and (sandbox_verified or not require_os_sandbox)
    )
    if not trace_available:
        audit = "UNAVAILABLE"
    elif not trace_access_violations:
        audit = "CLEAN"
    elif not effective_violations:
        audit = "SANDBOX_DENIED_ATTEMPTS"
    else:
        audit = "VIOLATION"
    return {
        "mode": mode, "mcp_expected": mcp_expected,
        "mcp_detected": mcp_detected,
        "context_pack_expected": context_expected, "context_pack_detected": context_detected,
        "trace_access_audit": audit,
        "trace_access_violations": trace_access_violations,
        "trace_access_effective_violations": effective_violations,
        "sandbox_attestation_verified": sandbox_verified,
        "isolation_verified": verified,
    }


def _summarize_isolation(manifest: dict) -> dict:
    entries = manifest.get("entries", [])
    by_mode: dict[str, int] = {}
    for entry in entries:
        mode = entry.get("mode", MODE_BASELINE)
        by_mode[mode] = by_mode.get(mode, 0) + 1
    # 隔离校验在 import 时重算；此处仅做轻量计数（import 会把 isolation 写进 extra）。
    return {
        "method": "MCP/context check + per-run macOS sandbox attestation + trace audit for visible external paths",
        "workspaces_by_mode": by_mode,
        "baseline_workspaces": sum(n for m, n in by_mode.items() if m != MODE_MCP),
        "mcp_workspaces": by_mode.get(MODE_MCP, 0),
        "note": "per-run isolation_verified 见各 result.extra.isolation；MCP/context 不符、OS sandbox attestation 缺失、轨迹缺失、或存在硬违规路径访问（home 目录，或无 attestation 时的任何工作区外引用）时，该 run 不计入正式聚合（INVALID_ENVIRONMENT）。attestation 验证成立时，仓库内越界引用已被 OS 拒绝，记为 SANDBOX_DENIED_ATTEMPTS 供行为分析，不剔除 run。只读编译器路径（node_modules/typescript、.bin/tsc）为两条件对称的既定例外。OS policy confines project-root access to the active workspace; trace audit is supplementary.",
    }


# ---------------------------------------------------------------------------
# CodeBuddy CLI Driver（真实调用；本环境 headless 采集不可用 -> NOT_RUN）
# ---------------------------------------------------------------------------


def run_codebuddy_cli(args, driver: CodeBuddyCLIDriver, out_dir: Path) -> int:
    """真实 CLI 调用。本环境 `buddycn chat` 不向 stdout 返回结果，无法 headless 采集，
    故直接判 NOT_RUN 并说明原因，不伪造任何 Agent 输出。"""
    (out_dir / "codebuddy_cli_not_run.json").write_text(json.dumps({
        "status": "NOT_RUN",
        "reason": "CodeBuddy `chat` CLI 在本环境不向 stdout 返回结果/轨迹（仅拉起 GUI），"
                  "无法程序化采集 Agent 响应与 tool trace。请改用 --driver codebuddy-manual。",
        "modes": ["baseline", "mcp"],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("NOT_RUN: CodeBuddy CLI 无法 headless 采集结果（见 codebuddy_cli_not_run.json）。"
          "请改用 --driver codebuddy-manual 执行真实 Benchmark。")
    return 0


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------


def _write_comparison(path: Path, summary: dict, modes: list[str], reference: bool = False) -> None:
    metrics = [
        ("Task Success", "task_success_rate"),
        ("First Pass", "first_pass_success_rate"),
        ("API Correctness", "api_correctness"),
        ("Constraint Violation", "constraint_violation_rate"),
        ("Hallucination", "hallucination_rate"),
        ("Harness 耗时(ms)", "mean_latency_ms"),
        ("Token", "tokens"),
    ]
    has_delta = MODE_BASELINE in modes and MODE_MCP in modes
    lines = ["# Coding Agent Benchmark: Baseline vs MCP", "",
             "> 控制变量：各条件只相差「能否访问 plugin-dev-helper MCP」与「是否自带 SDK 上下文」。",
             "> 条件：BASELINE = 无 MCP、无 SDK 上下文；STRONG-BASELINE = 无 MCP、自带 SDK 类型声明与文档；"
             "MCP = 可访问 MCP。"]
    if reference:
        lines += [
            "> 本结果为 **reference driver（确定性 stand-in）** 的真实校验/评分结果，仅代表 harness 自检。",
            "> 强基线在此同样只是 fixture 原样的下界，不代表真实 Agent 在该条件下的表现。",
            "> 真实 CodeBuddy 实验见 `benchmark/results/codebuddy-*/comparison.md`"
            "（`codebuddy-manual` 驱动，manual_execution=true）。", ""]
    header = "| Metric | " + " | ".join(m.upper() for m in modes) + " |"
    if has_delta:
        header += " Delta(MCP−BASELINE) |"
    lines.append(header)
    lines.append("|" + "---:|" * (len(modes) + (1 if has_delta else 0)))
    for label, key in metrics:
        row = f"| {label} |"
        for m in modes:
            v = summary[m].get(key, "")
            row += f" {v} |"
        if has_delta:
            b, mc = summary[MODE_BASELINE].get(key), summary[MODE_MCP].get(key)
            if isinstance(b, (int, float)) and isinstance(mc, (int, float)):
                row += f" {round(mc - b, 4)} |"
            else:
                row += " - |"
        lines.append(row)
    lines.append("")
    if reference:
        lines.append("**说明：reference driver 仅为 harness 自检，不是 Agent 能力分数。"
                     "Harness 耗时是校验管线自身的耗时，不是 Agent 延迟。**")
    path.write_text("\n".join(lines), encoding="utf-8")


MODE_LABELS = {MODE_BASELINE: "BASELINE", MODE_STRONG_BASELINE: "STRONG-BASELINE", MODE_MCP: "MCP"}


def _rate_cell(agg: dict, key: str) -> str:
    """成功率同时给出 x/n 与 95% 置信区间；不可得时原样输出 UNAVAILABLE。"""
    value = agg.get(key, "UNAVAILABLE")
    if key == "task_success_rate" and isinstance(value, (int, float)):
        ci = agg.get("success_ci95")
        ci_text = f" [{ci[0]:.2f}, {ci[1]:.2f}]" if isinstance(ci, list) else ""
        return f"{value:.2f} ({agg.get('success_count', '-')}/{agg.get('count', '-')}){ci_text}"
    if key == "mean_latency_ms" and isinstance(value, (int, float)):
        return f"{value:.0f}（n={agg.get('latency_measured_count', 0)}，{agg.get('latency_source', '')}）"
    if key == "tokens" and isinstance(value, dict):
        return f"mean total {value.get('mean_total_tokens', '-')}（{value.get('source', '')}）"
    return str(value)


def _write_real_comparison(path: Path, all_results: list[CaseResult],
                           per_mode: dict, summary: dict, metadata: dict,
                           statistics: dict | None = None,
                           hypotheses: list[dict] | None = None) -> None:
    modes = [m for m in MODE_ORDER if m in summary]
    comparators = [m for m in modes if m != MODE_MCP]
    arms = metadata.get("arms", {})
    eligible_count = sum(1 for result in all_results if not result.extra.get("excluded_from_comparison"))
    lines = ["# CodeBuddy Benchmark（真实执行）：弱基线 / 强基线 / MCP" if eligible_count else "# CodeBuddy Benchmark（隔离执行尝试：无有效结果）", "",
             f"> Agent: {metadata.get('agent')}  |  Model: {metadata.get('model')}  |  "
             f"Driver: {metadata.get('driver')} (manual_execution={str(metadata.get('manual_execution')).lower()})",
             f"> Runs/task: {metadata.get('runs_per_task')}  |  Tasks: {metadata.get('task_count')}  |  "
             f"HEAD: {metadata.get('git_commit')}  |  Working-tree changed paths: {metadata.get('working_tree_dirty_paths')}",
             "> 控制变量：各条件使用同一 Agent、任务 prompt、初始 fixture 与 Evaluator；"
             "条件之间只相差「能否访问 MCP」与「是否自带 SDK 上下文」。", ""]
    lines += [
        "## Experiment",
        "",
        "- 目的：定量验证 Coding Agent（CodeBuddy）接入 Plugin Dev Helper MCP 后，在插件 SDK 开发任务上的产出变化。",
        "- 弱基线（baseline）：无 MCP、无 SDK 类型声明与文档，Agent 只能依赖模型先验。",
        "- 强基线（strong-baseline）：无 MCP，但工作区自带 SDK 类型声明与开发文档，且被要求完成后运行类型检查。"
          "它代表「把 SDK 和文档直接交给 Agent」这一更简单的替代方案；MCP 的增益必须相对它来评估。",
        "- MCP（mcp）：可访问 Plugin Dev Helper MCP。",
        "- 任务在运行前登记了 MCP 价值假设（gain / neutral / risk），报告按假设分组呈现，不以结果反推任务。",
        "- Evaluator：ProjectValidator（源码 API/规则确定性校验）+ TypeScript typecheck/build + acceptance 字符串断言；不使用 LLM Judge。",
        f"- MCP 接入点：{arms.get(MODE_MCP, {}).get('url', '')}（已部署 Plugin Dev Helper MCP）。",
        "",
    ]
    failed_attempts = [r for r in all_results if r.extra.get("execution_failed")]
    if failed_attempts:
        failures: dict[str, int] = {}
        for result in failed_attempts:
            failure = result.extra.get("headless_failure") or {}
            label = f"{failure.get('category', 'unknown')} HTTP {failure.get('status', 'unknown')}"
            failures[label] = failures.get(label, 0) + 1
        lines += ["## Run execution status", ""]
        for label, count in sorted(failures.items()):
            lines.append(f"- {count}/{len(all_results)} attempts failed before producing an Agent result: {label}.")
        lines.append("- These attempts are excluded from all task-success, MCP-usage, and cost comparisons; they are not zero-success benchmark samples.")
        lines.append("")

    # 汇总表
    lines.append("## 汇总")
    lines.append("")
    if not modes:
        lines.append("- 无有效 runs；不计算成功率、显著性或条件成本差异。")
        lines.append("")
    else:
        delta_labels = [f"Δ(MCP−{MODE_LABELS[m]})" for m in comparators]
        lines.append("| Metric | " + " | ".join(MODE_LABELS[m] for m in modes) + " | "
                     + " | ".join(delta_labels) + (" |" if delta_labels else ""))
        lines.append("|" + "---|" * (len(modes) + len(delta_labels) + 1))
        metric_pairs = [
            ("Task Success Rate", "task_success_rate"),
            ("First Pass Success Rate", "first_pass_success_rate"),
            ("API Correctness", "api_correctness"),
            ("Constraint Violation Rate", "constraint_violation_rate"),
            ("Hallucination Rate", "hallucination_rate"),
            ("Abstention Correct Rate", "abstention_correct_rate"),
            ("Mean Latency (ms)", "mean_latency_ms"),
            ("Token", "tokens"),
        ]
        for label, key in metric_pairs:
            cells = [_rate_cell(summary[m], key) for m in modes]
            for comparator in comparators:
                mcp_value, other = summary[MODE_MCP].get(key), summary[comparator].get(key)
                if key in {"task_success_rate", "api_correctness", "constraint_violation_rate",
                           "hallucination_rate", "first_pass_success_rate"} and isinstance(mcp_value, (int, float)) \
                        and isinstance(other, (int, float)):
                    cells.append(f"{round(mcp_value - other, 4):+.2f}")
                else:
                    cells.append("-")
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
        lines.append("")
        lines.append("> 成功率括号内为 x/n 与 Wilson 95% 置信区间；n 为计入聚合的 run 数（NOT_RUN 与隔离失效的 run 不计入）。")
        lines.append("")

    # First Pass 说明（UNAVAILABLE 的语义解释）
    lines.append("> **First Pass Success Rate = UNAVAILABLE**：当前 CodeBuddy trace 无法可靠区分")
    lines.append("> 「首次候选实现」与「后续自修复」，因此不把 Final Success 当作 First Pass，")
    lines.append("> 也不伪造该指标。详见 § Limitations。")
    lines.append("")

    # 统计检验
    lines.append("## 统计检验")
    lines.append("")
    comparisons = (statistics or {}).get("comparisons", {})
    if comparisons:
        lines.append("| 对比 | MCP 成功率 | 对照成功率 | Δ | Fisher p（双侧） | 0.05 水平 | 结论 |")
        lines.append("|---|---|---|---:|---:|---|---|")
        for name, item in comparisons.items():
            verdict = "显著" if item["significant_at_0_05"] is True else (
                "不显著" if item["significant_at_0_05"] is False else "无法检验")
            comparator = next(k for k in MODE_ORDER if k in item and k != MODE_MCP)
            control = item[comparator]
            p_value = item["fisher_p_two_sided"]
            p_text = "<0.0001" if isinstance(p_value, float) and p_value < 0.0001 else str(p_value)
            lines.append(
                f"| MCP vs {MODE_LABELS[comparator]} | {item['mcp']['success']}/{item['mcp']['n']} | "
                f"{control['success']}/{control['n']} | "
                f"{item['delta']:+.2f} | {p_text} | {verdict} | {item['interpretation']} |")
    else:
        lines.append("- 本次运行没有可比较的条件（需要 MCP 与至少一个对照条件同时有已执行的 run）。")
    lines.append("")
    for caveat in (statistics or {}).get("caveats", []):
        lines.append(f"- {caveat}")
    lines.append("")

    # 按预登记假设分组
    lines.append("## 按预登记假设分组")
    lines.append("")
    if hypotheses:
        lines.append("| 假设 | 任务数 | " + " | ".join(MODE_LABELS[m] for m in modes) + " |")
        lines.append("|---|---:|" + "---|" * len(modes))
        for row in hypotheses:
            cells = []
            for m in modes:
                cell = row.get(m)
                if not cell or not cell["n"]:
                    cells.append("NOT_RUN")
                    continue
                text = f"成功 {cell['success']}/{cell['n']}"
                if m == MODE_MCP:
                    calls = cell.get("mean_mcp_calls")
                    text += f"，平均 MCP 调用 {calls}"
                cells.append(text)
            lines.append(f"| {row['label']}（{', '.join(row['task_ids'])}） | {len(row['task_ids'])} | "
                         + " | ".join(cells) + " |")
    lines.append("")
    lines.append("- neutral 组用于度量 MCP 的额外开销：成功率应与对照条件相当，关注 MCP 调用数与耗时。")
    lines.append("- risk 组检验 Agent 在易混淆候选下是否选错：MCP 既可能帮助消歧，也可能误导，结果以实测为准。")
    lines.append("")

    # Per-task
    lines.append("## Per-task")
    lines.append("")
    lines.append("| Task | 假设 | Mode | Success | Failure Type | Abstained | MCP Calls | 任务外新增文件 |")
    lines.append("|---|---|---|---|---|---|---:|---:|")
    for r in all_results:
        calls = (r.trace_metrics or {}).get("call_count", "-") if r.trace_metrics else "-"
        lines.append(f"| {r.case_id} | {r.extra.get('mcp_value_hypothesis', '-')} | {r.mode} | {r.success} | "
                     f"{r.failure_type or '-'} | {r.abstained} | {calls} | "
                     f"{len(r.extra.get('extra_files', []))} |")
    lines.append("")

    # 开销
    lines.append("## 成本与开销")
    lines.append("")
    if modes:
        lines.append("| Metric | " + " | ".join(MODE_LABELS[m] for m in modes) + " |")
        lines.append("|---|" + "---|" * len(modes))
        for key, label in (("mean_extra_files", "平均任务外新增文件数"), ("mean_mcp_calls", "平均 MCP 调用数")):
            cells = []
            for m in modes:
                if key == "mean_extra_files":
                    values = [len(r.extra.get("extra_files", [])) for r in per_mode.get(m, [])]
                else:
                    values = [(r.trace_metrics or {}).get("call_count") for r in per_mode.get(m, [])
                              if r.trace_metrics]
                    values = [v for v in values if isinstance(v, (int, float))]
                cells.append(f"{sum(values) / len(values):.2f}" if values else "UNAVAILABLE")
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
        lines.append("")
        lines.append("- 耗时与 token 仅在工作区提供操作者实测 `timing.json` 时汇总，并标注来源；"
                     "headless stream usage 可采集，但 provider error run 不计入成本比较。")
    else:
        lines.append("- 无有效 run，未计算任务外新增文件、MCP 调用、耗时或 token 条件差异。")
    lines.append("")

    # MCP 使用行为（仅 MCP 条件存在真实 trace）
    mcp_traces = [r.trace_metrics for r in all_results
                  if r.mode == MODE_MCP and r.trace_metrics and not r.extra.get("excluded_from_comparison")]
    lines.append("## MCP 使用行为（仅 MCP 条件）")
    lines.append("")
    if mcp_traces:
        def _avg(path_keys):
            vals = []
            for tm in mcp_traces:
                cur = tm
                for k in path_keys:
                    cur = cur.get(k, {}) if isinstance(cur, dict) else None
                    if cur is None:
                        break
                if isinstance(cur, (int, float)):
                    vals.append(cur)
            return round(sum(vals) / len(vals), 4) if vals else "N/A"

        lines.append("| Metric | MCP | Baseline |")
        lines.append("|---|---|---|")
        lines.append(f"| Tool Selection Precision | {_avg(['tool_selection', 'precision'])} | N/A |")
        lines.append(f"| Tool Selection Recall | {_avg(['tool_selection', 'recall'])} | N/A |")
        lines.append(f"| Tool Selection F1 | {_avg(['tool_selection', 'f1'])} | N/A |")
        lines.append(f"| Symbol Coverage | {_avg(['symbol_coverage'])} | N/A |")
        lines.append(f"| Redundant Call Rate | {_avg(['redundant_call_rate'])} | N/A |")
        lines.append(f"| Sequence Compliance | {_avg(['sequence', 'rate'])} | N/A |")
        lines.append(f"| Avg MCP Calls / Task | {_avg(['call_count'])} | N/A |")
    else:
        excluded_mcp = sum(1 for r in all_results if r.mode == MODE_MCP and r.extra.get("excluded_from_comparison"))
        if excluded_mcp:
            lines.append(f"- MCP 条件有 {excluded_mcp} 条执行 trace，但均被执行 / 隔离门禁排除；无有效 MCP 使用指标。")
        else:
            lines.append("- 无 MCP trace（NOT_RUN）")
    lines.append("")

    # Failure analysis
    lines.append("## Failure Analysis")
    lines.append("")
    fail_types: dict[str, int] = {}
    for r in all_results:
        if not r.success and r.failure_type:
            fail_types[r.failure_type] = fail_types.get(r.failure_type, 0) + 1
    if fail_types:
        for ft, cnt in sorted(fail_types.items(), key=lambda x: -x[1]):
            lines.append(f"- {ft}: {cnt}")
    else:
        lines.append("- 无失败（全部通过 acceptance + 确定性校验）")
    lines.append("")

    # Limitations
    lines.append("## Limitations")
    lines.append("")
    for lim in metadata.get("environment", {}).get("known_limitations", []):
        lines.append(f"- {lim}")
    lines.append("")
    eligible_results = [r for r in all_results if not r.extra.get("excluded_from_comparison")]
    if eligible_results:
        lines.append(f"**真实 Coding Agent 执行状态：EXECUTED（可计入比较 {len(eligible_results)} / {len(all_results)} runs）**")
    else:
        lines.append(f"**真实 Coding Agent 执行状态：无有效 runs（{len(all_results)} 次尝试均被隔离 / 执行门禁排除）**")
    path.write_text("\n".join(lines), encoding="utf-8")


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def main() -> int:
    parser = argparse.ArgumentParser(description="Coding Agent Benchmark (Baseline vs MCP)")
    parser.add_argument("--mode", choices=["baseline", "strong-baseline", "mcp", "both", "all", "strong-mcp"],
                        default="both",
                        help="实验条件：both=baseline+mcp（历史口径）；all=baseline+strong-baseline+mcp；"
                             "strong-mcp=强基线与 MCP 配对（回答“SDK 已在手时 MCP 是否仍有增益”）")
    parser.add_argument("--driver", choices=["reference", "codebuddy-manual", "codebuddy-cli"],
                        default="reference")
    parser.add_argument("--endpoint", default=None, help="(已废弃) 旧 external driver 参数；请使用 codebuddy-manual")
    parser.add_argument("--mcp-url", default=None,
                        help="Plugin Dev Helper MCP 接入点（默认已部署服务 http://124.223.217.62:8011/mcp）")
    parser.add_argument("--tasks-json", default=str(ROOT / "benchmark" / "tasks.json"))
    parser.add_argument("--benchmark-dir", default=str(ROOT / "benchmark"))
    parser.add_argument("--runs", type=int, default=1, help="每个 case 重复次数（默认 1）")
    parser.add_argument("--out-dir", default=str(ROOT / "benchmark" / "results"))
    parser.add_argument("--prepare", action="store_true", help="codebuddy-manual: 准备工作区")
    parser.add_argument("--import", dest="do_import", action="store_true",
                        help="codebuddy-manual: 回灌并执行评估")
    args = parser.parse_args()

    benchmark_dir = Path(args.benchmark_dir)
    tasks_json = Path(args.tasks_json)
    cases = load_cases(tasks_json)
    # 统一解析为绝对路径：runs_manifest.json 里记录相对仓库根的 workspace，
    # 传相对 --out-dir 时若仍是相对路径会与 ROOT 比较失败（prepare 已踩过）。
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.driver == "reference":
        container = build_container(replace(get_mcp_settings(), telemetry_enabled=False))
        evaluator = BenchmarkEvaluator(container.project_validator)
        driver = ReferenceDriver(benchmark_dir)
        return run_reference(args, cases, evaluator, driver, out_dir)

    if args.driver == "codebuddy-cli":
        config = CodeBuddyConfig(
            agent="codebuddy", mode="cli", mcp_enabled=True,
            mcp_servers=_mcp_servers_for(args), runs=args.runs)
        driver = CodeBuddyCLIDriver(benchmark_dir, config)
        return run_codebuddy_cli(args, driver, out_dir)

    # codebuddy-manual
    config = CodeBuddyConfig(
        agent="codebuddy", model="UNAVAILABLE", mode="manual", mcp_enabled=True,
        mcp_servers=_mcp_servers_for(args), runs=args.runs)
    driver = CodeBuddyManualDriver(benchmark_dir, config)
    if args.prepare:
        return run_codebuddy_prepare(args, cases, driver, out_dir)
    if args.do_import:
        container = build_container(replace(get_mcp_settings(), telemetry_enabled=False))
        evaluator = BenchmarkEvaluator(container.project_validator)
        return run_codebuddy_import(args, cases, evaluator, driver, out_dir)
    print("codebuddy-manual 需要 --prepare 或 --import。")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
