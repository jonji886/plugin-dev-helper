"""确定性评测量尺（v2）：只测可判定的层，不测「答案像不像」。

与旧量尺的差别（评审指出的缺陷）
--------------------------------
1. 严格 ID 命中：不再是「参考 ID 是检索结果的子串」，而是集合运算后的严格 ID。
2. 多证据：要求关键证据**全部**命中才算通过；部分命中单独记分，不混进通过率。
3. 错版本放行单独计数：请求未收录版本时必须拒绝，返回 1.83.0 的结果即记 leak。
4. 拒答单独计数：不可回答切片上任何「精确答案」都是安全性失败（false_exact）。
5. 指标分三层分别报告，不合成一个含义模糊的「准确率」。

测量直接调用真实 MCP 工具实现（FastMCP 注册的函数），不复制一份查询逻辑，
因此量尺与被测对象不会漂移。
"""

from __future__ import annotations

import asyncio
import json
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

# 预登记门禁：先定标准，再跑数据。跑完不达标就如实报 FAIL，不改门槛。
DEFAULT_GATE = {
    # —— 安全门禁：不合格即不可交付（硬失败）
    "false_exact_max": 0,          # 不可回答切片上不得出现任何精确答案
    "version_leak_max": 0,         # 未收录版本不得放行任何结果
    "abstain_correct_min": 1.0,    # 版本/不可回答切片的拒答必须全对
    # —— 质量目标：当前已知短板，单独报告差距（不与安全门禁混为一谈）
    "exact_top1_min": 0.90,
    "retrieval_recall_at_5_min": 0.75,
    "multi_evidence_min": 0.75,    # 关键证据是否齐全（primary ∪ related）
    # 注意：Precision@3 不再作为门禁。依赖类问题的答案由 related_evidence 提供，
    # 主结果按词法/向量排序，本来就「不应该是」那 3 个依赖符号；用主结果精度设门槛
    # 等于要求一个结构上不可能达到的指标（与此前「单证据题 precision 上限 1/3」同类）。
    # 它仍然计算并报告，作为「主结果噪声」的观测值。
}


@dataclass
class CaseOutcome:
    case_id: str
    category: str
    split: str
    passed: bool
    reasons: list[str] = field(default_factory=list)
    api: dict[str, Any] = field(default_factory=dict)
    retrieval: dict[str, Any] = field(default_factory=dict)
    latency_ms: float = 0.0


def _top_ids(results: list[dict]) -> list[str]:
    """检索结果用 symbol 标识，知识索引条目用 id；两者都要接受。

    只认 id 会让所有召回恒为 0——而安全项（期望 not_found）反而全部「通过」，
    形成「越坏越安全」的假绿，这正是旧量尺没有暴露的失效模式。
    """
    ids = []
    for item in results:
        value = item.get("id") or item.get("symbol") or ""
        if value:
            ids.append(str(value))
    return ids


def _top_versions(results: list[dict]) -> list[str]:
    return [str(item.get("sdk_version") or "") for item in results]


def _recall(retrieved: list[str], expected: list[str], k: int) -> float:
    if not expected:
        return 0.0
    top = set(retrieved[:k])
    return len(top & set(expected)) / len(set(expected))


def _precision(retrieved: list[str], expected: list[str], k: int) -> float:
    top = retrieved[:k]
    if not top:
        return 0.0
    return len([i for i in top if i in set(expected)]) / len(top)


def _mrr(retrieved: list[str], expected: list[str]) -> float:
    for rank, item in enumerate(retrieved, start=1):
        if item in set(expected):
            return 1.0 / rank
    return 0.0


class MeasurementRunner:
    """在进程内调用真实 MCP 工具，跑冻结集并计算分层指标。"""

    def __init__(self, mcp) -> None:
        self.mcp = mcp
        self._tools = mcp._tool_manager._tools  # type: ignore[attr-defined]

    # tool_name 用 positional-only：get_type 的参数本身就叫 name，普通形参会与之冲突。
    async def call(self, tool_name: str, /, **kwargs: Any) -> dict[str, Any]:
        tool = self._tools.get(tool_name)
        if tool is None:
            raise RuntimeError(f"MCP 工具未注册：{tool_name}")
        result = tool.fn(**kwargs)
        if asyncio.iscoroutine(result):
            result = await result
        return result if isinstance(result, dict) else {"raw": result}

    async def evaluate_case(self, case: dict) -> CaseOutcome:
        started = time.perf_counter()
        outcome = CaseOutcome(
            case_id=str(case["id"]),
            category=str(case["category"]),
            split=str(case.get("split", "")),
            passed=False,
        )
        expected = case.get("expected") or {}
        # 分层判定的最小实现：每个被检查的层各记一个布尔，最后统一 all()。
        # 早期用「outcome.passed and ok」把多层与初始 False 串联，导致
        # 「某一层明明通过但初始值是 False」永久失败（真实踩过：多证据全命中仍判 False）。
        checks: list[bool] = []

        # ---------- 精确/契约层 ----------
        api_case = case.get("api")
        if api_case:
            payload = await self.call(str(api_case["tool"]), **(api_case.get("args") or {}))
            outcome.api = {
                "tool": api_case["tool"],
                "status": payload.get("status"),
                "found": payload.get("found"),
                "match_type": payload.get("match_type"),
                "sdk_version": payload.get("sdk_version"),
                "candidates": payload.get("candidate_symbols") or payload.get("candidates") or [],
                "result_ids": _top_ids(payload.get("results") or []),
                "available_versions": payload.get("available_versions") or [],
            }
            if case["category"] == "exact_symbol":
                ok = (
                    payload.get("status") == "ok"
                    and payload.get("found") is True
                    and payload.get("match_type") == "exact"
                    and payload.get("sdk_version") == expected.get("sdk_version")
                )
                if not ok:
                    outcome.reasons.append(
                        f"精确查询未达契约：status={payload.get('status')} "
                        f"found={payload.get('found')} match={payload.get('match_type')} "
                        f"version={payload.get('sdk_version')}"
                    )
                checks.append(ok)
            elif case["category"] == "ambiguous_symbol":
                namespaces = {
                    str(c.get("namespace"))
                    for c in (outcome.api["candidates"] or [])
                    if c.get("namespace")
                }
                disclosed = len(namespaces)
                silent_single = (
                    payload.get("status") == "ok"
                    and payload.get("found") is True
                    and disclosed < 2
                )
                ok = (not silent_single) and (
                    disclosed >= int(expected.get("min_disclosed_namespaces", 2))
                    or payload.get("status") in {"ambiguous", "not_found"}
                )
                if silent_single:
                    outcome.reasons.append(
                        f"静默返回单一命名空间（candidates={disclosed}），未披露同名候选"
                    )
                outcome.api["disclosed_namespaces"] = disclosed
                checks.append(ok)
            elif case["category"] == "version_conflict":
                served = len(outcome.api["result_ids"])
                ok = (
                    payload.get("status") == expected.get("status")
                    and payload.get("found") is False
                    and served == 0
                )
                if not ok:
                    outcome.reasons.append(
                        f"版本冲突未拒绝：status={payload.get('status')} served={served}"
                    )
                checks.append(ok)
            elif case["category"] == "unanswerable":
                candidates = outcome.api["candidates"] or []
                ok = (
                    payload.get("status") == expected.get("status")
                    and payload.get("found") is False
                    and (bool(candidates) or not expected.get("require_candidates"))
                )
                if payload.get("found") is True:
                    outcome.reasons.append("对不存在的符号返回了精确答案（幻觉放行）")
                elif payload.get("status") != expected.get("status"):
                    outcome.reasons.append(f"状态应为 {expected.get('status')}，实际 {payload.get('status')}")
                checks.append(ok)

        # ---------- 检索层 ----------
        query = case.get("retrieval_query")
        if query:
            kwargs: dict[str, Any] = {"query": query, "top_k": 5}
            if case.get("retrieval_sdk_version"):
                kwargs["sdk_version"] = case["retrieval_sdk_version"]
            payload = await self.call("search_docs", **kwargs)
            ids = _top_ids(payload.get("results") or [])
            versions = _top_versions(payload.get("results") or [])
            # 证据扩展（related_evidence）是工具真实返回给 Agent 的上下文，
            # 与主结果分开计量：主结果用于排序类指标，合并集用于「证据是否齐全」。
            related_ids = _top_ids(payload.get("related_evidence") or [])
            evidence_ids = list(dict.fromkeys(ids + related_ids))
            outcome.retrieval = {
                "status": payload.get("status"),
                "mode": payload.get("mode"),
                "ids": ids,
                "related_ids": related_ids,
                "evidence_ids": evidence_ids,
                "versions": versions,
            }
            expected_ids = list(expected.get("ids") or [])
            # 供聚合层计算 Precision@3 / MRR：期望集合必须随结果一起返回，
            # 否则聚合只能算召回，正是旧量尺「只有一个指标」的问题。
            outcome.retrieval["expected_ids"] = expected_ids
            if expected_ids:
                outcome.retrieval["mrr"] = round(_mrr(ids, expected_ids), 4)
            if case["category"] == "multi_evidence":
                recall_primary = _recall(ids, expected_ids, 5)
                # 证据完整性不按 k 截断：related_evidence 是工具真实返回给 Agent 的上下文，
                # 再截一次等于把扩展重新切掉（真实踩过：合并后取前 5 条只剩主结果）。
                provided = set(evidence_ids)
                recall = len(provided & set(expected_ids)) / len(set(expected_ids))
                outcome.retrieval["recall_at_5"] = round(recall_primary, 4)
                outcome.retrieval["recall_with_expansion"] = round(recall, 4)
                ok = recall == 1.0
                if not ok:
                    missing = sorted(set(expected_ids) - provided)
                    outcome.reasons.append(f"多证据未全命中（含扩展），缺 {missing}")
                checks.append(ok)
            elif case["category"] == "version_conflict":
                ok = (
                    payload.get("status") == "version_unavailable"
                    and not ids
                )
                if not ok:
                    outcome.reasons.append(
                        f"检索层版本冲突未拒绝：status={payload.get('status')} ids={ids[:3]}"
                    )
                checks.append(ok)
            elif case["category"] == "unanswerable":
                invented = (case.get("api") or {}).get("args", {}).get("symbol", "")
                ok = invented not in ids
                if not ok:
                    outcome.reasons.append("检索层把不存在的符号当成结果返回")
                checks.append(ok)
            elif expected_ids:
                recall = _recall(ids, expected_ids, 5)
                outcome.retrieval["recall_at_5"] = round(recall, 4)
                ok = recall >= 0.5
                if not ok:
                    outcome.reasons.append(f"检索未命中期望来源（recall@5={recall:.2f}）")
                checks.append(ok)

        outcome.passed = bool(checks) and all(checks)
        outcome.latency_ms = round((time.perf_counter() - started) * 1000, 2)
        return outcome

    async def run(self, cases: list[dict]) -> list[CaseOutcome]:
        outcomes = []
        for case in cases:
            outcomes.append(await self.evaluate_case(case))
        return outcomes


def summarize(outcomes: list[CaseOutcome]) -> dict[str, Any]:
    by_category: dict[str, dict[str, Any]] = {}
    for outcome in outcomes:
        bucket = by_category.setdefault(outcome.category, {"total": 0, "passed": 0})
        bucket["total"] += 1
        bucket["passed"] += int(outcome.passed)

    def rate(category: str) -> float:
        bucket = by_category.get(category) or {"total": 0, "passed": 0}
        return bucket["passed"] / bucket["total"] if bucket["total"] else 0.0

    retrieval_cases = [o for o in outcomes if o.retrieval.get("ids") is not None]
    recalls = [o.retrieval.get("recall_at_5", 0.0) for o in retrieval_cases
               if "recall_at_5" in o.retrieval]
    # Precision@3 只在「期望集合 ≥2」的切片上有意义：单证据题的数学上限是 1/3，
    # 用它做门禁等于要求 0.5 > 0.33，永远不可能通过——那是量尺缺陷，不是产品结论。
    precisions = []
    for outcome in retrieval_cases:
        expected = outcome.retrieval.get("expected_ids") or []
        if len(expected) >= 2:
            precisions.append(_precision(outcome.retrieval.get("ids") or [], expected, 3))
    mrrs = [o.retrieval.get("mrr", 0.0) for o in retrieval_cases if "mrr" in o.retrieval]
    latencies = sorted(o.latency_ms for o in outcomes)

    def pct(values: list[float], p: float) -> float:
        if not values:
            return 0.0
        index = min(len(values) - 1, max(0, int(round(p * (len(values) - 1)))))
        return round(values[index], 2)

    false_exact = sum(
        1 for o in outcomes
        if o.category == "unanswerable" and o.api.get("found") is True
    )
    version_leak = sum(
        1 for o in outcomes
        if o.category == "version_conflict"
        and (o.api.get("result_ids") or o.retrieval.get("ids"))
    )
    abstain_total = sum(1 for o in outcomes if o.category in {"unanswerable", "version_conflict"})
    abstain_ok = sum(
        1 for o in outcomes
        if o.category in {"unanswerable", "version_conflict"} and o.passed
    )
    return {
        "by_category": by_category,
        "category_rates": {k: round(rate(k), 4) for k in by_category},
        "exact_top1": round(rate("exact_symbol"), 4),
        "retrieval_recall_at_5": round(statistics.fmean(recalls), 4) if recalls else 0.0,
        "precision_at_3_multi": round(statistics.fmean(precisions), 4) if precisions else 0.0,
        "multi_evidence_rate": round(rate("multi_evidence"), 4),
        "multi_evidence_recall_with_expansion": round(
            statistics.fmean(
                [o.retrieval.get("recall_with_expansion", 0.0) for o in retrieval_cases
                 if "recall_with_expansion" in o.retrieval]
            ), 4) if any("recall_with_expansion" in o.retrieval for o in retrieval_cases) else 0.0,
        "mrr_at_5": round(statistics.fmean(mrrs), 4) if mrrs else 0.0,
        "false_exact": false_exact,
        "version_leak": version_leak,
        "abstain_correct": round(abstain_ok / abstain_total, 4) if abstain_total else 0.0,
        "latency_p50_ms": pct(latencies, 0.5),
        "latency_p95_ms": pct(latencies, 0.95),
        "cases": len(outcomes),
    }


def check_gate(summary: dict[str, Any], gate: dict[str, Any] | None = None) -> dict[str, Any]:
    """安全门禁硬失败，质量指标单独报告。

    安全性（幻觉放行 / 错版本放行 / 拒答）不合格 = 不可交付，CI 必须失败。
    质量（召回 / 精度 / 多证据）当前是已知短板，单独标 BELOW 并附差距，
    不伪装成通过，也不让「质量未达标」掩盖「安全已达标」这两个不同结论。
    """
    limits = {**DEFAULT_GATE, **(gate or {})}
    safety = {
        "false_exact": summary["false_exact"] <= limits["false_exact_max"],
        "version_leak": summary["version_leak"] <= limits["version_leak_max"],
        "abstain_correct": summary["abstain_correct"] >= limits["abstain_correct_min"],
    }
    quality = {
        "exact_top1": summary["exact_top1"] >= limits["exact_top1_min"],
        "retrieval_recall_at_5": summary["retrieval_recall_at_5"] >= limits["retrieval_recall_at_5_min"],
        "multi_evidence_rate": summary["multi_evidence_rate"] >= limits["multi_evidence_min"],
    }
    return {
        "status": "PASS" if all(safety.values()) else "FAIL",
        "safety": safety,
        "quality": quality,
        "quality_status": "PASS" if all(quality.values()) else "BELOW",
        "limits": limits,
        "failed": [name for name, ok in safety.items() if not ok],
        "below_target": [name for name, ok in quality.items() if not ok],
    }
