"""汇总 2×2：校验器可得性 × 是否强制，四种条件的结果表。

四个格子
--------
- 公网·不强制：benchmark/results/hard-20261221 的 mcp 条件（8 个知识工具，无项目校验）
- 公网·强制   ：benchmark/results/gate-ab/public-on（同样 8 工具，harness 强制校验并修复一次）
- 本地·不强制 ：benchmark/results/gate-ab/off（9 工具）
- 本地·强制   ：benchmark/results/gate-ab/on（9 工具 + 强制）
"""

from __future__ import annotations

import glob
import json
import os
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATE_AB = ROOT / "benchmark" / "results" / "gate-ab"
MCP_TOOLS = {
    "search_docs", "get_api", "get_type", "get_related_symbols", "get_examples",
    "validate_api_usage", "get_plugin_constraints", "get_plugin_scaffold",
    "validate_plugin_project",
}


def _latest_raw(base: Path) -> list[dict]:
    runs = sorted(base.glob("codebuddy-*"))
    if not runs:
        raise SystemExit(f"缺少 import 结果：{base}")
    return json.loads((runs[-1] / "raw_results.json").read_text(encoding="utf-8"))


def _gate_rows(base: Path) -> dict[str, dict]:
    path = base / "gate_ab_runs.json"
    if not path.is_file():
        return {}
    return {row["task_id"]: row for row in json.loads(path.read_text(encoding="utf-8"))}


def _trace_tools(base: Path) -> Counter:
    counter: Counter = Counter()
    for path in glob.glob(str(base / "workspaces" / "mcp" / "*" / "trace.json")):
        trace = json.loads(Path(path).read_text(encoding="utf-8"))
        for call in trace["tasks"][0]["calls"]:
            if call["tool"] in MCP_TOOLS:
                counter[call["tool"]] += 1
    return counter


FIXTURES = ROOT / "benchmark" / "fixtures"
TASK_FIXTURES = {
    "T13": "T13-multifile-roundtrip",
    "T14": "T14-export-flow",
    "T15": "T15-readonly-object",
    "T16": "T16-list-and-select",
}


def _untouched(workspace: Path, task: str) -> bool:
    """工作区里的源码是否与 fixture 完全一致（一致 = Agent 未真正产出实现）。"""
    fixture = FIXTURES / TASK_FIXTURES.get(task, "")
    if not fixture.is_dir() or not workspace.is_dir():
        return False
    checked = 0
    for path in fixture.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".ts", ".js"}:
            continue
        relative = path.relative_to(fixture)
        candidate = workspace / relative
        if not candidate.is_file():
            continue
        checked += 1
        if candidate.read_text(encoding="utf-8", errors="ignore") != path.read_text(encoding="utf-8", errors="ignore"):
            return False
    return checked > 0


def _arm(base: Path, *, mode_filter: str | None, gate_enabled: bool) -> dict:
    rows = _latest_raw(base)
    if mode_filter:
        rows = [r for r in rows if r["mode"] == mode_filter]
    success = sum(1 for r in rows if r["success"])
    violations = sum(1 for r in rows if r.get("constraint_violation"))
    gates = _gate_rows(base)
    repairs = sum(1 for g in gates.values() if g.get("runs", 1) > 1)
    elapsed = [r["latency_ms"] / 1000 for r in rows if r.get("latency_ms")]
    tokens = [r["tokens"]["total"] for r in rows if isinstance(r.get("tokens"), dict)]
    tools = _trace_tools(base)
    workspaces = {p.name.split("-")[0]: p for p in (base / "workspaces" / "mcp").glob("*-r0")}
    incomplete = sum(1 for task, ws in workspaces.items() if _untouched(ws, task))
    return {
        "tasks": len(rows), "success": success, "violations": violations, "incomplete": incomplete,
        "repairs": repairs if gate_enabled else 0,
        "mean_elapsed": round(sum(elapsed) / len(elapsed), 1) if elapsed else None,
        "mean_tokens": round(sum(tokens) / len(tokens)) if tokens else None,
        "validator_calls": tools.get("validate_plugin_project", 0),
        "mcp_calls": sum(tools.values()),
        "per_task": {r["case_id"]: bool(r["success"]) for r in rows},
    }


def main() -> int:
    cells = {
        ("public", False): _arm(ROOT / "benchmark" / "results" / "hard-20261221", mode_filter="mcp", gate_enabled=False),
        ("public", True): _arm(GATE_AB / "public-on", mode_filter=None, gate_enabled=True),
        ("local", False): _arm(GATE_AB / "off", mode_filter=None, gate_enabled=False),
        ("local", True): _arm(GATE_AB / "on", mode_filter=None, gate_enabled=True),
    }
    lines = [
        "# 2×2：校验器可得性 × 是否强制",
        "",
        "同一批任务（T13–T16）、同一 Agent、同一模型；公网 8 个知识工具（不含项目校验），本地 9 个工具（含）。",
        "",
        "| | 不强制 | 强制（修复≤1） |",
        "|---|---:|---:|",
    ]
    for access, label in (("public", "公网 8 工具（校验器不可用）"), ("local", "本地 9 工具（校验器可用）")):
        off, on = cells[(access, False)], cells[(access, True)]
        lines.append(
            f"| **{label}** | {off['success']}/{off['tasks']} 通过，{off['violations']} 规则违规 | "
            f"{on['success']}/{on['tasks']} 通过，{on['violations']} 规则违规，修复 {on['repairs']} 次 |"
        )
    lines += ["", "## 明细", "", "| 条件 | 成功率 | 规则违规 | 未完成（源码未改） | 修复轮次 | 平均耗时 | 平均 token | 自查校验器调用 | MCP 调用总数 |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for (access, gated), data in cells.items():
        name = ("公网" if access == "public" else "本地") + ("·强制" if gated else "·不强制")
        lines.append(
            f"| {name} | {data['success']}/{data['tasks']} | {data['violations']} | {data['incomplete']} | {data['repairs']} | "
            f"{data['mean_elapsed']} s | {data['mean_tokens']} | {data['validator_calls']} | {data['mcp_calls']} |"
        )
    lines += ["", "## 逐任务", "", "| 任务 | 公网·不强制 | 公网·强制 | 本地·不强制 | 本地·强制 |", "|---|---|---|---|---|"]
    tasks = sorted({t for data in cells.values() for t in data["per_task"]})
    for task in tasks:
        row = [("通过" if cells[(a, g)]["per_task"].get(task) else "失败") for a, g in
               (("public", False), ("public", True), ("local", False), ("local", True))]
        lines.append(f"| {task} | {row[0]} | {row[1]} | {row[2]} | {row[3]} |")
    lines += ["", "> 每个条件仅 4 个任务、单次运行、单一模型；差异只能作为方向性证据，不构成统计结论。"]
    out = GATE_AB / "matrix.md"
    out.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
    print(chr(10).join(lines))
    print(f"\n[matrix] 写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
