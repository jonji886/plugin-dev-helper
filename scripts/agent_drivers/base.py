"""Agent Driver 公共抽象与数据结构。

本文件不依赖任何具体 Agent 实现，是 Harness 与 Driver 之间的契约层。
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# 任何无法获取的数据统一标记为 UNAVAILABLE（不估算、不伪造）。
UNAVAILABLE = "UNAVAILABLE"

# AgentRunResult.status 取值
STATUS_OK = "ok"
STATUS_MANUAL_PENDING = "manual_pending"
STATUS_MANUAL_REQUIRED = "manual_required"
STATUS_ERROR = "error"
STATUS_TIMEOUT = "timeout"


@dataclass
class AgentRunResult:
    """单次 Agent 执行的结果（与具体 Agent 实现无关）。

    字段对应 benchmark/README.md 与任务书要求：
    status / workspace / started_at / finished_at / latency_ms / exit_code /
    stdout(response) / stderr(error) / tool_calls / token_usage / trace_path / metadata。
    无法获取的项保持 UNAVAILABLE 或空容器，绝不以估计值填充。
    """

    status: str
    workspace: str
    started_at: str = ""
    finished_at: str = ""
    latency_ms: float = 0.0
    exit_code: Optional[int] = None
    stdout: str = ""          # Agent 最终响应 / 输出
    stderr: str = ""          # Agent 错误输出
    tool_calls: list[dict] = field(default_factory=list)
    token_usage: Any = UNAVAILABLE   # str | dict；CodeBuddy 不提供则 UNAVAILABLE
    trace_path: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class CodeBuddyConfig:
    """CodeBuddy 真实调用的配置（以当前本机真实机制为准）。"""

    agent: str = "codebuddy"
    model: str = UNAVAILABLE
    cli_path: str = ""                       # buddycn 可执行文件绝对路径
    mode: str = "manual"                     # cli | manual
    mcp_enabled: bool = False                # 该组实验是否允许访问 Plugin Dev Helper MCP
    mcp_servers: dict = field(default_factory=dict)   # name -> {type, url, description}
    profile: str = ""                        # CodeBuddy profile（用于 MCP 作用域隔离）
    timeout_seconds: int = 600
    runs: int = 1


class BenchmarkDriver:
    """产出 artifact（相对路径 -> 内容）。

    `produce` 负责把 fixture 复制到隔离工作区，并按条件叠加参考解 / MCP 配置。
    Harness 之后对 workspace 运行确定性 Evaluator。具体 Agent 的「执行」由派生类决定：
    - ReferenceDriver：确定性 stand-in，mcp 模式直接叠加参考解。
    - CodeBuddyManualDriver：准备工作区供真实 Agent 执行（manual_pending），再 import 结果。
    - CodeBuddyCLIDriver：真实调用 `buddycn chat`，无法采集结果时明确报错。
    """

    def produce(self, case, mode: str, workspace: Path) -> dict[str, str]:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# 实验条件（arm）
# ---------------------------------------------------------------------------

MODE_BASELINE = "baseline"                  # 无 MCP、无 SDK 上下文（模型先验，弱基线）
MODE_STRONG_BASELINE = "strong-baseline"    # 无 MCP，但自带 SDK 类型声明与文档并被要求跑类型检查
MODE_MCP = "mcp"                            # 接入 Plugin Dev Helper MCP
MODE_ORDER = (MODE_BASELINE, MODE_STRONG_BASELINE, MODE_MCP)

# 任务不得使用 MCP 的条件；其余条件必须能访问 MCP。
NO_MCP_MODES = (MODE_BASELINE, MODE_STRONG_BASELINE)

# 强基线上下文包在隔离工作区内的位置（与线上 MCP 使用同一份 SDK 类型声明与文档）。
CONTEXT_SDK_DIR = Path("node_modules") / "@manycore" / "idp-sdk"
CONTEXT_DOCS_DIR = Path("docs")
CONTEXT_PACK_SENTINEL = CONTEXT_SDK_DIR / "index.d.ts"


def resolve_modes(mode_arg: str) -> list[str]:
    """把 --mode 参数解析为条件列表；顺序固定，报告列顺序随之稳定。

    strong-mcp：只跑「强基线 vs MCP」的配对对照，用于回答真正要回答的问题——
    在 Agent 已经拿到同一版本 SDK 类型声明与文档时，MCP 是否仍然改善交付。
    """
    if mode_arg == "both":
        return [MODE_BASELINE, MODE_MCP]
    if mode_arg == "all":
        return list(MODE_ORDER)
    if mode_arg == "strong-mcp":
        return [MODE_STRONG_BASELINE, MODE_MCP]
    return [mode_arg]


def context_pack_present(workspace: Path) -> bool:
    return (Path(workspace) / CONTEXT_PACK_SENTINEL).is_file()


def install_context_pack(workspace: Path, sdk_dir: Path, docs_dir: Path,
                         base_tsconfig: Path | None = None) -> list[str]:
    """把 SDK 类型声明与开发文档复制进工作区，并让 tsconfig 在工作区内自洽。

    fixture 的 tsconfig 以 `../tsconfig.base.json` 和 `../../../node_modules/...` 引用仓库内的文件；
    复制到隔离工作区后这两个引用都悬空（等价于「未安装 SDK」）。强基线代表「开发者已 npm install
    SDK」的真实环境，因此把基础编译选项内联进 tsconfig，并让 SDK 引用指向工作区内的类型声明，
    使类型检查可以直接运行。返回复制进来的相对路径。
    """
    workspace = Path(workspace)
    copied: list[str] = []
    for source_dir, target_dir in ((sdk_dir, CONTEXT_SDK_DIR), (docs_dir, CONTEXT_DOCS_DIR)):
        if not Path(source_dir).is_dir():
            continue
        for item in sorted(Path(source_dir).rglob("*")):
            if not item.is_file() or "node_modules" in item.relative_to(source_dir).parts:
                continue
            relative = target_dir / item.relative_to(source_dir)
            target = workspace / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8")
            copied.append(str(relative))

    tsconfig_path = workspace / "tsconfig.json"
    if tsconfig_path.is_file():
        config = json.loads(tsconfig_path.read_text(encoding="utf-8"))
        if base_tsconfig and base_tsconfig.is_file():
            base = json.loads(base_tsconfig.read_text(encoding="utf-8"))
            compiler_options = dict(base.get("compilerOptions") or {})
            compiler_options.update(config.get("compilerOptions") or {})
            config["compilerOptions"] = compiler_options
        config.pop("extends", None)
        config["files"] = [f"./{CONTEXT_PACK_SENTINEL.as_posix()}"]
        tsconfig_path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return copied


def strong_baseline_note(tsc_cmd: str | None) -> str:
    """强基线的环境说明：写进 task_prompt.md，是本条件的处理变量（treatment）之一。"""
    check_command = f"{tsc_cmd} --noEmit -p tsconfig.json" if tsc_cmd else "npx tsc --noEmit -p tsconfig.json"
    return (
        "\n## 环境说明\n\n"
        "- 本工程已包含插件 SDK 的类型声明（`node_modules/@manycore/idp-sdk/index.d.ts`）"
        "和开发文档（`docs/`），可直接阅读。\n"
        "- 本任务不可访问任何 MCP 工具；SDK 用法以工程内的类型声明为准。\n"
        f"- 完成后必须运行类型检查 `{check_command}`，并修复到无错误后再交付。\n"
    )


def copy_tree(src: Path, dst: Path) -> None:
    """复制任务源码，排除 SDK 安装目录和已有编译产物，避免参考输出泄漏给 Agent。"""
    dst.mkdir(parents=True, exist_ok=True)
    for current, dirs, _ in os.walk(dst):
        dirs[:] = [name for name in dirs if name != "node_modules"]
        stale = [name for name in dirs if name in {"dist", "build"}]
        if stale:
            paths = [str((Path(current) / name).relative_to(dst)) for name in stale]
            raise ValueError("refusing to reuse workspace with pre-existing build outputs: " + ", ".join(paths))
    excluded_parts = {"node_modules", "dist", "build"}
    for item in src.rglob("*"):
        relative = item.relative_to(src)
        if excluded_parts.intersection(relative.parts):
            continue
        target = dst / relative
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8")


def normalize_codebuddy_trace(
    raw: dict, run_id: str = "", agent: str = "", condition: str = ""
) -> dict:
    """把 CodeBuddy 任意形态的 trace 归一化到 benchmark canonical schema。

    canonical schema（benchmark/traces/README.md）：
      {run_id, agent, condition, tasks:[
        {task_id, accepted, abstained,
         calls:[{seq, tool, arguments, status, is_mcp?}], symbols_queried}]}

    评分器 `scripts/check_agent_trace.py` 只依赖 canonical schema，不直接耦合
    CodeBuddy 私有格式。适配器在这里完成字段映射。
    """
    if not isinstance(raw, dict):
        return {"run_id": run_id, "agent": agent, "condition": condition, "tasks": []}
    tasks_out: list[dict] = []
    for t in raw.get("tasks", []) or []:
        calls_raw = t.get("calls", []) or []
        calls = []
        for i, c in enumerate(calls_raw, start=1):
            raw_tool = c.get("raw_tool") or c.get("tool") or c.get("name") or c.get("tool_name") or ""
            call = {
                "seq": c.get("seq", i),
                "tool": c.get("tool") or c.get("name") or c.get("tool_name") or "",
                "arguments": c.get("arguments") or c.get("input") or c.get("params") or {},
                "status": c.get("status") or c.get("result") or c.get("outcome") or "",
            }
            if "is_mcp" in c or str(raw_tool).startswith("mcp__"):
                call["is_mcp"] = bool(c.get("is_mcp", True))
            calls.append(call)
        symbols = t.get("symbols_queried") or t.get("symbols") or []
        tasks_out.append({
            "task_id": t.get("task_id") or t.get("id") or "",
            "accepted": bool(t.get("accepted", False)),
            "abstained": bool(t.get("abstained", False)),
            "calls": calls,
            "symbols_queried": list(symbols),
        })
    return {
        "run_id": raw.get("run_id") or run_id,
        "agent": raw.get("agent") or agent,
        "condition": raw.get("condition") or condition,
        "tasks": tasks_out,
    }
