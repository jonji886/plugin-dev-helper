"""CodeBuddy headless 执行器：对 --prepare 产出的一次性工作区逐个真实执行 Agent。

背景
----
`scripts/agent_drivers/codebuddy.py` 记录的历史结论是「buddycn chat 不向 stdout 返回结果」。
本机实测 CodeBuddy Code 2.189.0 已支持 `-p/--print` + `--output-format stream-json`，
并且支持 `--mcp-config`/`--strict-mcp-config` 精确控制 MCP 暴露面，因此可以真实 headless 采集：

- 每个工作区独立进程、独立 cwd，互不继承会话。
- 条件由 `--mcp-config` 决定：
  * mcp：注入 plugin-dev-helper（Streamable HTTP）
  * strong-baseline / baseline：`--strict-mcp-config` + 空 MCP 表，确保没有 MCP 可用
- 采集真实的 stream-json 事件，解析出最终回答、工具调用（含 MCP 工具名与参数）、
  token 用量与耗时；写入 `trace.json`（canonical schema）与 `timing.json`。
- 无法获取的项一律不写或写 UNAVAILABLE，绝不估算。

用法
----
    python scripts/run_codebuddy_headless.py --out-dir benchmark/results/<run> \
        --mcp-url http://124.223.217.62:8011/mcp [--only T01,T05] [--runs 1]

随后用原 Harness 回灌与评估：

    python scripts/run_coding_agent_benchmark.py --driver codebuddy-manual \
        --import --out-dir benchmark/results/<run> --mode strong-mcp
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MCP_SERVER_NAME = "plugin-dev-helper"
DEFAULT_MCP_URL = "http://124.223.217.62:8011/mcp"

# 隔离工作区内允许 Agent 自由编辑并调用已配置的 MCP 工具；仅该进程生效，不改用户全局设置。
# 实测：acceptEdits 下 MCP 工具（deferred，经 DeferExecuteTool 执行）会被拒绝，
# 那会让 mcp 条件退化成「有配置但不可用」，条件本身失效。因此统一用 bypassPermissions，
# 且对所有条件一致，避免把权限差异误记成 MCP 的效果。
PERMISSION_MODE = "bypassPermissions"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _mcp_config(mode: str, mcp_url: str) -> tuple[str, bool]:
    """返回（--mcp-config 的 JSON 字符串, 是否 strict）。"""
    if mode == "mcp":
        return json.dumps(
            {
                "mcpServers": {
                    MCP_SERVER_NAME: {
                        "type": "http",
                        "url": mcp_url,
                        "description": "Plugin Developer MCP（SDK/API/规则/脚手架）",
                    }
                }
            },
            ensure_ascii=False,
        ), True
    # 非 MCP 条件：显式空表 + strict，确保不会读到用户级 MCP 配置。
    return json.dumps({"mcpServers": {}}), True


def _tool_name(raw: str) -> str:
    """把 CodeBuddy 的工具名归一化成可评分的形态：mcp__server__tool -> tool。"""
    name = str(raw or "")
    if name.startswith("mcp__"):
        parts = name.split("__")
        if len(parts) >= 3:
            return "__".join(parts[2:])
    return name


def parse_stream(lines: list[str]) -> dict[str, Any]:
    """解析 stream-json 事件：最终回答、工具调用序列、token 用量、耗时。"""
    final_text = ""
    result_event: dict[str, Any] = {}
    calls: list[dict] = []
    evidence: list[str] = []
    seq = 0
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = event.get("type")
        if etype == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    seq += 1
                    tool = block.get("name") or ""
                    inputs = block.get("input") or {}
                    # 本版 CodeBuddy 把 MCP 工具登记为 deferred 工具，统一经 DeferExecuteTool
                    # 执行；真实工具名与参数在嵌套的 toolName / params 里。不展开就会把
                    # 「是否真的查询了 MCP」记成 0，使 MCP 条件无法证明。
                    if tool == "DeferExecuteTool" and isinstance(inputs, dict):
                        nested = str(inputs.get("toolName") or "")
                        if nested:
                            calls.append({
                                "seq": seq,
                                "tool": _tool_name(nested),
                                "raw_tool": nested,
                                "arguments": inputs.get("params") or {},
                                "status": "requested",
                                "is_mcp": nested.startswith("mcp__"),
                            })
                            continue
                    calls.append({
                        "seq": seq,
                        "tool": _tool_name(tool),
                        "raw_tool": tool,
                        "arguments": inputs,
                        "status": "requested",
                        "is_mcp": str(tool).startswith("mcp__"),
                    })
                elif block.get("type") == "text":
                    text = str(block.get("text") or "")
                    if text.strip():
                        final_text = text if not final_text else final_text + "\n" + text
        elif etype == "user":
            # 工具结果：把 MCP 调用标记为已返回，并记录是否出现 not_found 降级证据
            for block in (event.get("message") or {}).get("content") or []:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                payload = block.get("content")
                text = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, str) else payload
                for call in reversed(calls):
                    if call["status"] == "requested":
                        call["status"] = "error" if block.get("is_error") else "ok"
                        break
                for marker in ("not_found", "version_unavailable", "candidate_symbols"):
                    if marker in text and marker not in evidence:
                        evidence.append(marker)
        elif etype == "result":
            result_event = event
            if isinstance(event.get("result"), str) and event["result"].strip():
                final_text = event["result"]
    usage: dict[str, Any] = {}
    raw_usage = result_event.get("usage") or {}
    if isinstance(raw_usage, dict):
        for key in ("input_tokens", "output_tokens"):
            if isinstance(raw_usage.get(key), int):
                usage[key] = raw_usage[key]
        if usage:
            usage["total"] = sum(usage.values())
    errors_info = result_event.get("errors_info") or []
    failure = None
    if errors_info and isinstance(errors_info[0], dict):
        first_error = errors_info[0]
        failure = {
            "status": first_error.get("status"),
            "code": first_error.get("code"),
            "category": first_error.get("category"),
        }
    elif result_event.get("is_error"):
        failure = {"subtype": result_event.get("subtype") or "error_during_execution"}
    return {
        "final_text": final_text,
        "calls": calls,
        "usage": usage,
        "duration_ms": result_event.get("duration_ms"),
        "num_turns": result_event.get("num_turns"),
        "model_usage": result_event.get("modelUsage") or {},
        "evidence": evidence,
        "is_error": bool(result_event.get("is_error")),
        "failure": failure,
        "subtype": result_event.get("subtype"),
        "session_id": result_event.get("session_id"),
    }


def _preexisting_generated_outputs(workspace: Path) -> list[str]:
    """Return pre-existing dist/build directories outside SDK dependency trees."""
    outputs: list[str] = []
    for current, dirs, _ in os.walk(workspace):
        dirs[:] = [name for name in dirs if name != "node_modules"]
        for name in list(dirs):
            if name in {"dist", "build"}:
                outputs.append(str((Path(current) / name).relative_to(workspace)))
                dirs.remove(name)
    return sorted(outputs)


def _sbpl_path(path: Path) -> str:
    value = str(path.resolve()).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{value}"'


def _invalid_environment_record(entry: dict, workspace: Path, evidence: str) -> dict[str, Any]:
    try:
        workspace_label = str(workspace.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        workspace_label = str(workspace)
    return {
        "task_id": entry.get("task_id"), "mode": entry.get("mode", ""),
        "run_index": entry.get("run_index", 0), "status": "invalid_environment",
        "exit_code": None, "elapsed_seconds": 0.0, "mcp_calls": 0, "tool_calls": 0,
        "models": [], "num_turns": 0, "usage": {}, "evidence": [evidence],
        "final_text_head": "Agent execution skipped because strict workspace isolation was unavailable.",
        "workspace": workspace_label, "at": _now(),
        "sandbox_backend": "UNAVAILABLE",
    }


def _sandbox_profile(workspace: Path) -> str:
    """Deny project-tree access except the active workspace and read-only TypeScript compiler."""
    root = ROOT.resolve()
    workspace = workspace.resolve()
    if not workspace.is_relative_to(root):
        raise ValueError("benchmark workspace must remain under the repository root")
    tsc_package = root / "node_modules" / "typescript"
    tsc_link = root / "node_modules" / ".bin" / "tsc"
    rules = [
        "(version 1)",
        "(allow default)",
        f"(deny file-read* (subpath {_sbpl_path(root)}))",
        f"(allow file-read* (subpath {_sbpl_path(tsc_package)}))",
        f"(allow file-read* (subpath {_sbpl_path(tsc_link)}))",
        f"(allow file-read* (subpath {_sbpl_path(workspace)}))",
        f"(deny file-write* (subpath {_sbpl_path(root)}))",
        f"(allow file-write* (subpath {_sbpl_path(workspace)}))",
    ]
    return " ".join(rules)


def _sandbox_attestation_path(out_root: Path, entry: dict) -> Path:
    def safe_part(value: object) -> str:
        text = str(value or "unknown")
        return "".join(char for char in text if char.isalnum() or char in "-_") or "unknown"

    name = f"{safe_part(entry.get('mode'))}-{safe_part(entry.get('task_id'))}-r{safe_part(entry.get('run_index', 0))}.json"
    return out_root.resolve() / "sandbox_attestations" / name


def execute_one(entry: dict, out_root: Path, mcp_url: str, timeout: int,
                cli: str, model: str | None = None) -> dict[str, Any]:
    workspace = Path(entry["workspace"])
    if not workspace.is_absolute():
        workspace = ROOT / workspace
    workspace = workspace.resolve()
    if not workspace.is_relative_to(ROOT.resolve()):
        return _invalid_environment_record(entry, workspace, "workspace path is outside repository root")
    sandbox_exec = shutil.which("sandbox-exec") if sys.platform == "darwin" else None
    if not sandbox_exec:
        return _invalid_environment_record(entry, workspace, "required macOS sandbox-exec is unavailable")
    preexisting_outputs = _preexisting_generated_outputs(workspace)
    if preexisting_outputs:
        return _invalid_environment_record(
            entry, workspace, "pre-existing generated outputs: " + ", ".join(preexisting_outputs)
        )
    sandbox_profile = _sandbox_profile(workspace)
    sandboxed = [sandbox_exec, "-p", sandbox_profile]
    prompt_path = workspace / "task_prompt.md"
    prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else entry.get("user_request", "")
    mode = entry.get("mode", "")
    config, strict = _mcp_config(mode, mcp_url)
    cmd = [
        cli, "-p", prompt,
        "--output-format", "stream-json",
        "--permission-mode", PERMISSION_MODE,
        "--mcp-config", config,
        "--allowedTools", "default,mcp__plugin-dev-helper__*",
        "--no-session-persistence",
    ]
    if model:
        cmd += ["--model", model]
    if strict:
        cmd.append("--strict-mcp-config")
    isolated_cmd = [*sandboxed, *cmd]
    run_env = os.environ.copy()
    # The CLI's full-pass switch is only asserted while the OS Seatbelt profile is active.
    run_env["CODEBUDDY_IS_SANDBOX"] = "1"

    started = time.time()
    status = "ok"
    stdout = stderr = ""
    try:
        proc = subprocess.run(
            isolated_cmd, cwd=str(workspace), capture_output=True, text=True, timeout=timeout, env=run_env,
        )
        stdout, stderr = proc.stdout, proc.stderr
        exit_code = proc.returncode
        if exit_code != 0:
            status = "error"
    except subprocess.TimeoutExpired as exc:
        status = "timeout"
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        exit_code = None
    elapsed = time.time() - started

    lines = stdout.splitlines()
    parsed = parse_stream(lines)
    if parsed["is_error"]:
        status = "error"
    (workspace / "agent_stdout.json").write_text(stdout, encoding="utf-8")
    if stderr.strip():
        (workspace / "agent_stderr.txt").write_text(stderr, encoding="utf-8")

    timing: dict[str, Any] = {"elapsed_seconds": round(elapsed, 1)}
    if parsed["usage"]:
        timing["input_tokens"] = parsed["usage"].get("input_tokens", 0)
        timing["output_tokens"] = parsed["usage"].get("output_tokens", 0)
    (workspace / "timing.json").write_text(
        json.dumps(timing, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    models = sorted((parsed.get("model_usage") or {}).keys())
    trace = {
        "run_id": "codebuddy-headless",
        "agent": "codebuddy",
        "condition": "with_mcp" if mode == "mcp" else "without_mcp",
        "tasks": [{
            "task_id": entry.get("task_id", ""),
            "accepted": False,          # 由 Harness 的确定性 Evaluator 判定，不由 Agent 自评
            "abstained": "not_found" in parsed["evidence"],
            "calls": [{k: c[k] for k in ("seq", "tool", "arguments", "status", "is_mcp") if k in c}
                      for c in parsed["calls"]],
            "symbols_queried": [
                str((c.get("arguments") or {}).get("symbol") or "").strip()
                for c in parsed["calls"]
                if str((c.get("arguments") or {}).get("symbol") or "").strip()
            ],
        }],
    }
    (workspace / "trace.json").write_text(
        json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    attestation_path = _sandbox_attestation_path(out_root, entry)
    attestation = {
        "status": "enforced",
        "backend": "macos-sandbox-exec",
        "scope": "repository-root-denied-except-active-workspace",
        "workspace": str(workspace.relative_to(ROOT)),
        "network_access": "allowed-for-model-and-mcp",
        "readonly_compiler_exceptions": ["node_modules/typescript", "node_modules/.bin/tsc"],
        "session_persistence": "disabled",
        "execution_status": status,
        "exit_code": exit_code,
    }
    attestation_path.parent.mkdir(parents=True, exist_ok=True)
    attestation_path.write_text(json.dumps(attestation, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "task_id": entry.get("task_id"),
        "mode": mode,
        "run_index": entry.get("run_index", 0),
        "status": status,
        "exit_code": exit_code,
        "elapsed_seconds": round(elapsed, 1),
        "mcp_calls": sum(1 for c in parsed["calls"] if c.get("is_mcp")),
        "tool_calls": len(parsed["calls"]),
        "models": models,
        "requested_model": model or "cli-default",
        "num_turns": parsed["num_turns"],
        "usage": parsed["usage"],
        "evidence": parsed["evidence"],
        "failure": parsed.get("failure"),
        "final_text_head": parsed["final_text"][:200],
        "workspace": str(workspace.relative_to(ROOT)),
        "sandbox_backend": "macos-sandbox-exec",
        "sandbox_attestation": str(attestation_path.relative_to(ROOT)),
        "at": _now(),
    }


def _cli_version(cli: str) -> str:
    executable = shutil.which(cli) or cli
    try:
        proc = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return "UNAVAILABLE"
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "UNAVAILABLE"


def main() -> int:
    parser = argparse.ArgumentParser(description="CodeBuddy headless 真实执行器")
    parser.add_argument("--out-dir", required=True, help="--prepare 使用的输出目录")
    parser.add_argument("--mcp-url", default=DEFAULT_MCP_URL)
    parser.add_argument("--modes", default="strong-baseline,mcp",
                        help="要执行的条件，逗号分隔；默认强基线与 MCP")
    parser.add_argument("--only", default="", help="只跑指定任务 id，逗号分隔")
    parser.add_argument("--timeout", type=int, default=900, help="单任务超时秒数")
    parser.add_argument("--cli", default="codebuddy")
    parser.add_argument("--model", default=None,
                        help="锁定 CodeBuddy 模型 ID（ADR-004 控制变量，两条件必须一致）；缺省用 CLI 默认模型")
    args = parser.parse_args()

    out_root = Path(args.out_dir)
    manifest_path = out_root / "runs_manifest.json"
    if not manifest_path.is_file():
        print(f"[headless] 未找到 {manifest_path}，请先 --prepare")
        return 2
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cli_version = _cli_version(args.cli)
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    only = {t.strip() for t in args.only.split(",") if t.strip()}

    entries = [
        e for e in manifest.get("entries", [])
        if e.get("mode") in modes and (not only or e.get("task_id") in only)
    ]
    print(f"[headless] 待执行 {len(entries)} 个工作区（modes={modes}）")
    records: list[dict] = []
    for index, entry in enumerate(entries, start=1):
        label = f"{entry.get('task_id')}-{entry.get('mode')}-r{entry.get('run_index', 0)}"
        print(f"[headless] ({index}/{len(entries)}) {label} ...", flush=True)
        record = execute_one(entry, out_root, args.mcp_url, args.timeout, args.cli, args.model)
        record["cli_version"] = cli_version
        records.append(record)
        print(
            f"           status={record['status']} elapsed={record['elapsed_seconds']}s "
            f"mcp_calls={record['mcp_calls']} tools={record['tool_calls']} "
            f"usage={record['usage']} models={record['models']}",
            flush=True,
        )
        (out_root / "headless_runs.json").write_text(
            json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    ok = sum(1 for r in records if r["status"] == "ok")
    print(f"[headless] 完成 {ok}/{len(records)}；记录见 {out_root / 'headless_runs.json'}")
    return 0 if ok == len(records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
