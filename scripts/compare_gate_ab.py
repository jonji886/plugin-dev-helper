"""汇总「有闸门 / 无闸门」两组结果，输出一张可核对的对照表。

数据来源
--------
- 每个 arm 的 @BT@gate_ab_runs.json@BT@（闸门记录：初始/最终 findings、修复轮次、耗时）
- 每个 arm 最近一次 import 的 @BT@raw_results.json@BT@（确定性 Evaluator 判定）
两组使用同一批任务、同一 Agent、同一本地 MCP、同一模型；唯一差别是是否强制校验并修复一次。
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "benchmark" / "results" / "gate-ab"


def _latest_results(arm: str) -> tuple[Path, list[dict]]:
    runs = sorted((BASE / arm).glob("codebuddy-*"))
    if not runs:
        raise SystemExit(f"{arm} 还没有 import 结果")
    run = runs[-1]
    return run, json.loads((run / "raw_results.json").read_text(encoding="utf-8"))


def _gate_records(arm: str) -> dict[str, dict]:
    path = BASE / arm / "gate_ab_runs.json"
    if not path.is_file():
        return {}
    return {row["task_id"]: row for row in json.loads(path.read_text(encoding="utf-8"))}


def _arm_summary(arm: str) -> dict:
    run_dir, rows = _latest_results(arm)
    gates = _gate_records(arm)
    total = len(rows)
    success = sum(1 for r in rows if r["success"])
    rule_violations = sum(1 for r in rows if r.get("constraint_violation"))
    repairs = sum(1 for tid, g in gates.items() if g.get("runs", 1) > 1)
    blocked_initial = sum(1 for tid, g in gates.items()
                          if g.get("gate_record", {}).get("initial", {}).get("blocking_count", 0) > 0)
    final_blocked = sum(1 for tid, g in gates.items()
                        if g.get("gate_record", {}).get("final", {}).get("blocking_count", 0) > 0)
    elapsed = [r["latency_ms"] / 1000 for r in rows if r.get("latency_ms")]
    tokens = [r["tokens"]["total"] for r in rows if isinstance(r.get("tokens"), dict)]
    return {
        "arm": arm, "run_dir": str(run_dir.relative_to(ROOT)), "tasks": total,
        "success": success, "rule_violations": rule_violations,
        "repairs": repairs, "blocked_initial": blocked_initial, "final_blocked": final_blocked,
        "mean_elapsed_s": round(sum(elapsed) / len(elapsed), 1) if elapsed else None,
        "mean_tokens": round(sum(tokens) / len(tokens)) if tokens else None,
        "per_task": {r["case_id"]: {"success": r["success"],
                                     "violation": bool(r.get("constraint_violation")),
                                     "failure": r.get("failure_type", "")}
                     for r in rows},
    }


def main() -> int:
    off = _arm_summary("off")
    on = _arm_summary("on")
    lines = [
        "# 闸门 A/B 对照（本地 MCP）",
        "",
        "两组同任务、同 Agent、同本地 MCP、同模型；唯一差别是生成后是否强制跑确定性校验并修复一次。",
        "",
        "| 指标 | B 组（无闸门） | A 组（有闸门，修复≤1） |",
        "|---|---:|---:|",
        f"| 任务成功率 | {off['success']}/{off['tasks']} | {on['success']}/{on['tasks']} |",
        f"| 规则违规任务数 | {off['rule_violations']} | {on['rule_violations']} |",
        f"| 初始被闸门阻断 | {off['blocked_initial']}（未启用） | {on['blocked_initial']} |",
        f"| 修复后仍被阻断 | {off['final_blocked']}（未启用） | {on['final_blocked']} |",
        f"| 实际修复轮次 | {off['repairs']} | {on['repairs']} |",
        f"| 平均耗时（s） | {off['mean_elapsed_s']} | {on['mean_elapsed_s']} |",
        f"| 平均 token | {off['mean_tokens']} | {on['mean_tokens']} |",
        "",
        "## 逐任务",
        "",
        "| 任务 | B 组 | A 组 |",
        "|---|---|---|",
    ]
    for task in sorted(set(off["per_task"]) | set(on["per_task"])):
        def cell(arm):
            data = arm["per_task"].get(task, {})
            if not data:
                return "—"
            if data["success"]:
                return "通过"
            reason = data.get("failure") or "失败"
            return f"失败（{reason}）" + ("，规则违规" if data.get("violation") else "")
        lines.append(f"| {task} | {cell(off)} | {cell(on)} |")
    out = BASE / "comparison.md"
    out.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
    print(chr(10).join(lines))
    print(f"\n[compare] 写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
