"""跑确定性分层评测（冻结集 dev / holdout）并输出门禁结论。

用法：
    python scripts/run_measurement.py --split dev
    python scripts/run_measurement.py --split holdout --no-gate
    python scripts/run_measurement.py --split all --gate-file eval/gate.json

设计：不调用任何 LLM。需要模型判断的「答案层」不在本脚本内，缺 LLM 时明确 NOT_RUN，
不把关键词匹配冒充成答案正确率。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp_server.config import get_mcp_settings  # noqa: E402
from mcp_server.runtime import build_container  # noqa: E402
from mcp_server.server import create_mcp_server  # noqa: E402
from eval.measurement import MeasurementRunner, check_gate, summarize  # noqa: E402

DEFAULT_CASES_VERSION = "v1"
# v2 是独立留出集（无 dev 切片），用于「实现冻结后的一次性评估」。
CASES_VERSION = DEFAULT_CASES_VERSION


def load_cases(split: str, version: str = DEFAULT_CASES_VERSION) -> list[dict]:
    cases_dir = ROOT / "eval" / f"cases_{version}"
    if split == "all":
        files = [path for path in (cases_dir / "dev.json", cases_dir / "holdout.json") if path.is_file()]
    else:
        files = [cases_dir / f"{split}.json"]
    cases: list[dict] = []
    for path in files:
        if not path.is_file():
            raise SystemExit(f"缺少冻结集文件：{path}（先运行 scripts/build_eval_cases.py）")
        cases.extend(json.loads(path.read_text(encoding="utf-8")))
    return cases


def _write_report(path: Path, split: str, summary: dict, gate: dict, outcomes) -> None:
    lines = [
        f"# 确定性评测报告（{split}）",
        "",
        "本报告只覆盖可确定性判定的层：精确查询契约、严格 ID 检索、版本拒绝、拒答。",
        "答案层（自然语言正确性）不在本报告内——它需要真实 LLM，缺数据时标 NOT_RUN。",
        "",
        "## 汇总",
        "",
        "### 安全门禁（硬性，不合格即不可交付）",
        "",
        "| 指标 | 值 | 门禁 |",
        "|---|---:|---:|",
        f"| 幻觉放行（不可回答切片） | {summary['false_exact']} | = 0 |",
        f"| 错版本放行（版本冲突切片） | {summary['version_leak']} | = 0 |",
        f"| 拒答正确率 | {summary['abstain_correct']:.2%} | = 100% |",
        "",
        f"**安全门禁：{gate['status']}**" + (f"（未通过：{', '.join(gate['failed'])}）" if gate["failed"] else ""),
        "",
        "### 质量指标（当前短板单独报告，不与安全混算）",
        "",
        "| 指标 | 值 | 目标 | 结论 |",
        "|---|---:|---:|---|",
        f"| 精确符号 Top-1（match_type=exact） | {summary['exact_top1']:.2%} | ≥ {gate['limits']['exact_top1_min']:.0%} | {'PASS' if gate['quality']['exact_top1'] else 'BELOW'} |",
        f"| 检索 Recall@5 | {summary['retrieval_recall_at_5']:.2%} | ≥ {gate['limits']['retrieval_recall_at_5_min']:.0%} | {'PASS' if gate['quality']['retrieval_recall_at_5'] else 'BELOW'} |",
        f"| 多证据关键证据齐全率 | {summary['multi_evidence_rate']:.2%} | ≥ {gate['limits']['multi_evidence_min']:.0%} | {'PASS' if gate['quality']['multi_evidence_rate'] else 'BELOW'} |",
        f"| 证据完整度（逐条平均，含扩展） | {summary.get('multi_evidence_recall_with_expansion', 0):.2%} | — | 观测 |",
        f"| Precision@3（主结果，观测用，不作门禁） | {summary['precision_at_3_multi']:.2%} | — | 观测 |",
        f"| MRR@5 | {summary['mrr_at_5']:.4f} | — | — |",
        f"| 延迟 P50 / P95 | {summary['latency_p50_ms']:.1f} ms / {summary['latency_p95_ms']:.1f} ms | — | — |",
        "",
        f"**质量结论：{gate['quality_status']}**" + (f"（未达标：{', '.join(gate['below_target'])}）" if gate.get("below_target") else ""),
        "",
        "## 分类通过率",
        "",
        "| 分类 | 通过 / 总数 |",
        "|---|---:|",
    ]
    for category, bucket in sorted(summary["by_category"].items()):
        lines.append(f"| {category} | {bucket['passed']} / {bucket['total']} |")
    failed = [o for o in outcomes if not o.passed]
    lines += ["", f"## 未通过案例（{len(failed)} 条）", ""]
    if not failed:
        lines.append("无。")
    else:
        lines += ["| 案例 | 分类 | 原因 |", "|---|---|---|"]
        for outcome in failed:
            reason = "；".join(outcome.reasons) or "未满足期望"
            lines.append(f"| {outcome.case_id} | {outcome.category} | {reason} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def main_async(args) -> int:
    version = args.cases_version
    cases = load_cases(args.split, version)
    settings = replace(get_mcp_settings(), telemetry_enabled=False)
    container = build_container(settings)
    mcp = create_mcp_server(settings, container)
    runner = MeasurementRunner(mcp)
    outcomes = await runner.run(cases)
    summary = summarize(outcomes)
    gate_file = Path(args.gate_file) if args.gate_file else (ROOT / "eval" / "gate.json")
    overrides = {}
    if gate_file.is_file():
        raw = json.loads(gate_file.read_text(encoding="utf-8"))
        overrides = {k: v for k, v in raw.items() if k in {
            "false_exact_max", "version_leak_max", "abstain_correct_min",
            "exact_top1_min", "retrieval_recall_at_5_min", "multi_evidence_min",
        }}
    gate = check_gate(summary, overrides)
    if args.no_gate:
        gate["status"] = "NOT_ENFORCED"
        gate["note"] = "本次运行未启用门禁（--no-gate）"

    results_dir = ROOT / "eval" / f"results_{version}"
    results_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "split": args.split,
        "cases_version": version,
        "case_count": len(cases),
        "summary": summary,
        "gate": gate,
        "details": [
            {
                "case_id": o.case_id,
                "category": o.category,
                "split": o.split,
                "passed": o.passed,
                "reasons": o.reasons,
                "api": o.api,
                "retrieval": o.retrieval,
                "latency_ms": o.latency_ms,
            }
            for o in outcomes
        ],
    }
    (results_dir / f"{args.split}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _write_report(results_dir / f"{args.split}.md", args.split, summary, gate, outcomes)

    print(json.dumps({"summary": summary, "gate": gate}, ensure_ascii=False, indent=2))
    print(f"[measurement] 报告：{results_dir / f'{args.split}.md'}")
    return 0 if gate["status"] in {"PASS", "NOT_ENFORCED"} else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    parser.add_argument("--cases-version", choices=["v1", "v2"], default=DEFAULT_CASES_VERSION,
                        help="冻结集版本；v2 为独立留出集（只应评估一次）")
    parser.add_argument("--gate-file", default="")
    parser.add_argument("--no-gate", action="store_true")
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
