"""A/B 实验：生成后强制跑确定性校验（闸门）vs 不校验。

设计
----
- 两组共用同一批任务、同一 Agent、同一本地 MCP 接入点、同一模型。
- 唯一差别：
  * off（B 组）：生成一次，直接交付。
  * on（A 组） ：生成后由 harness 强制调用 validate_plugin_project（与产品同一份 ProjectValidator），
    若存在 CRITICAL/HIGH，则把 finding（code/message/file/line/suggestion）作为证据回灌给 Agent
    只修一次，然后复验。修复预算固定为 1，不递归。
- 闸门是 harness 强制的，不是 Agent 自愿调用的：这样两组的信息与预算可控，
  比较的是有没有这道闸门，而不是 Agent 今天想不想跑校验。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_codebuddy_headless import _mcp_config, parse_stream  # noqa: E402

PERMISSION_MODE = "bypassPermissions"
BLOCKING = {"CRITICAL", "HIGH"}
# 与 Benchmark 评估器同口径：项目完整性（本地 dev server、manifest 脚手架）不计入规则错误，
# 否则闸门会把唯一一次修复预算花在「补 package.json」上，而不是本轮要测的插件行为规则。
EXCLUDED_PREFIXES = ("KJL-DEV-", "KJL-MANIFEST-")


def _validator():
    from mcp_server.config import get_mcp_settings
    from mcp_server.runtime import build_container

    settings = replace(get_mcp_settings(), telemetry_enabled=False)
    return build_container(settings).project_validator


def _validate(validator, workspace: Path) -> dict[str, Any]:
    result = validator.validate_project(workspace)
    issues = [
        {"code": i.code, "severity": i.severity, "file": i.file, "line": i.line,
         "message": i.message, "suggested_fix": i.suggested_fix}
        for i in result.issues
    ]
    raw_blocking = [i for i in issues if str(i["severity"]).upper() in BLOCKING]
    blocking = [i for i in raw_blocking if not str(i["code"]).startswith(EXCLUDED_PREFIXES)]
    return {"valid": not blocking, "issues": issues,
            "blocking": blocking, "blocking_count": len(blocking),
            "excluded_project_completeness": len(raw_blocking) - len(blocking)}


def _repair_prompt(findings: dict[str, Any]) -> str:
    lines = [
        "# 交付前修复（仅一轮）", "",
        "你的上一版实现被平台的确定性校验判为不可交付。必须按下述问题修复，不要重写无关文件。", "",
        "## 必须修复",
    ]
    for item in findings["blocking"]:
        location = str(item["file"]) + ":" + str(item["line"]) if item.get("file") else "(未知位置)"
        lines.append("- [" + str(item["severity"]) + "] " + str(item["code"]) + " @ " + location)
        lines.append("  问题：" + str(item["message"]))
        if item.get("suggested_fix"):
            lines.append("  建议：" + str(item["suggested_fix"]))
    lines += [
        "", "## 约束",
        "- 不要把插件 API 放进 UI 文件；UI 只能 postMessage，VM 用 defaultFrame 通信。",
        "- 不要在 VM 里 fetch / 使用 DOM / setTimeout；Promise 必须 catch。",
        "- 不得引入 SDK 中不存在的 API；不确定时用 MCP 的 get_api 查证。",
        "- 修完直接结束，不需要输出大段解释。",
    ]
    return chr(10).join(lines)


def _run_once(workspace: Path, prompt: str, mcp_url: str, timeout: int, cli: str) -> dict[str, Any]:
    config, _strict = _mcp_config("mcp", mcp_url)
    cmd = [cli, "-p", prompt, "--output-format", "stream-json",
           "--permission-mode", PERMISSION_MODE, "--mcp-config", config,
           "--strict-mcp-config", "--allowedTools", "default,mcp__plugin-dev-helper__*"]
    started = time.time()
    status = "ok"
    try:
        proc = subprocess.run(cmd, cwd=str(workspace), capture_output=True, text=True, timeout=timeout)
        stdout, exit_code = proc.stdout, proc.returncode
    except subprocess.TimeoutExpired as exc:
        status, exit_code = "timeout", None
        stdout = exc.stdout if isinstance(exc.stdout, str) else ""
    elapsed = time.time() - started
    parsed = parse_stream(stdout.splitlines())
    return {"status": status, "exit_code": exit_code, "elapsed": round(elapsed, 1),
            "stdout": stdout, "parsed": parsed}


def _merged_trace(runs: list[dict[str, Any]], task_id: str, gate: bool) -> dict[str, Any]:
    calls: list[dict] = []
    seq = 0
    evidence: set[str] = set()
    for run in runs:
        for call in run["parsed"]["calls"]:
            seq += 1
            calls.append({"seq": seq, "tool": call["tool"], "arguments": call["arguments"],
                          "status": call["status"]})
        evidence.update(run["parsed"]["evidence"])
    return {"run_id": "gate-ab", "agent": "codebuddy",
            "condition": "with_gate" if gate else "without_gate",
            "tasks": [{"task_id": task_id, "accepted": False,
                       "abstained": "not_found" in evidence,
                       "calls": calls,
                       "symbols_queried": [
                           str((c.get("arguments") or {}).get("symbol") or "").strip()
                           for c in calls
                           if str((c.get("arguments") or {}).get("symbol") or "").strip()]}]}


def run_workspace(entry: dict, *, gate: bool, mcp_url: str, timeout: int,
                  validator, cli: str) -> dict[str, Any]:
    workspace = Path(entry["workspace"])
    if not workspace.is_absolute():
        workspace = ROOT / workspace
    prompt_path = workspace / "task_prompt.md"
    prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else entry.get("user_request", "")

    first = _run_once(workspace, prompt, mcp_url, timeout, cli)
    (workspace / "agent_stdout.gen.json").write_text(first["stdout"], encoding="utf-8")
    runs = [first]
    gate_record: dict[str, Any] = {"gate_enabled": gate}
    if gate:
        initial = _validate(validator, workspace)
        gate_record["initial"] = {"valid": initial["valid"],
                                  "blocking_count": initial["blocking_count"],
                                  "codes": sorted({i["code"] for i in initial["blocking"]})}
        if initial["blocking"]:
            repair = _run_once(workspace, _repair_prompt(initial), mcp_url, timeout, cli)
            (workspace / "agent_stdout.repair1.json").write_text(repair["stdout"], encoding="utf-8")
            runs.append(repair)
            gate_record["repair_status"] = repair["status"]
        final = _validate(validator, workspace)
        gate_record["final"] = {"valid": final["valid"],
                                "blocking_count": final["blocking_count"],
                                "codes": sorted({i["code"] for i in final["blocking"]})}
    (workspace / "gate.json").write_text(json.dumps(gate_record, ensure_ascii=False, indent=2), encoding="utf-8")

    total_elapsed = round(sum(run["elapsed"] for run in runs), 1)
    usage = {"input_tokens": 0, "output_tokens": 0}
    for run in runs:
        for key in usage:
            usage[key] += int((run["parsed"]["usage"] or {}).get(key, 0) or 0)
    (workspace / "timing.json").write_text(json.dumps(
        {"elapsed_seconds": total_elapsed, "input_tokens": usage["input_tokens"],
         "output_tokens": usage["output_tokens"]}, ensure_ascii=False, indent=2), encoding="utf-8")
    (workspace / "trace.json").write_text(json.dumps(
        _merged_trace(runs, entry.get("task_id", ""), gate), ensure_ascii=False, indent=2), encoding="utf-8")

    return {"task_id": entry.get("task_id"), "gate": gate, "runs": len(runs),
            "elapsed": total_elapsed, "gate_record": gate_record,
            "mcp_calls": sum(1 for run in runs for c in run["parsed"]["calls"] if c.get("is_mcp"))}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--gate", choices=["on", "off"], required=True)
    parser.add_argument("--mcp-url", default="http://127.0.0.1:8001/mcp")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--only", default="")
    parser.add_argument("--cli", default="codebuddy")
    args = parser.parse_args()

    out_root = Path(args.out_dir)
    manifest = json.loads((out_root / "runs_manifest.json").read_text(encoding="utf-8"))
    only = {t.strip() for t in args.only.split(",") if t.strip()}
    entries = [e for e in manifest["entries"] if not only or e.get("task_id") in only]
    validator = _validator()
    records: list[dict] = []
    for index, entry in enumerate(entries, start=1):
        print(f"[gate-ab] ({index}/{len(entries)}) {entry.get('task_id')} gate={args.gate} ...", flush=True)
        record = run_workspace(entry, gate=args.gate == "on", mcp_url=args.mcp_url,
                               timeout=args.timeout, validator=validator, cli=args.cli)
        records.append(record)
        print("           runs=" + str(record["runs"]) + " elapsed=" + str(record["elapsed"]) +
              "s gate=" + json.dumps(record["gate_record"], ensure_ascii=False)[:160], flush=True)
        (out_root / "gate_ab_runs.json").write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[gate-ab] 完成 {len(records)} 个任务")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
