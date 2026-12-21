from __future__ import annotations

from pathlib import Path

from scripts.agent_drivers.base import copy_tree
from scripts.check_agent_trace import score_task
from scripts.run_coding_agent_benchmark import ROOT, verify_isolation


def test_copy_tree_excludes_prebuilt_output(tmp_path: Path) -> None:
    source = tmp_path / "fixture"
    (source / "src").mkdir(parents=True)
    (source / "dist").mkdir()
    (source / "build" / "nested").mkdir(parents=True)
    (source / "node_modules" / "pkg").mkdir(parents=True)
    (source / "src" / "vm.ts").write_text("// TODO", encoding="utf-8")
    (source / "dist" / "vm.js").write_text("reference answer", encoding="utf-8")
    (source / "build" / "nested" / "bundle.js").write_text("compiled output", encoding="utf-8")
    (source / "node_modules" / "pkg" / "index.js").write_text("dependency", encoding="utf-8")

    target = tmp_path / "workspace"
    copy_tree(source, target)

    assert (target / "src" / "vm.ts").is_file()
    assert not (target / "dist").exists()
    assert not (target / "build").exists()
    assert not (target / "node_modules").exists()


def test_verify_isolation_rejects_parent_traversal_and_cross_workspace_reads(tmp_path: Path) -> None:
    workspace = tmp_path / "run" / "mcp" / "T01-r0"
    sibling = tmp_path / "run" / "strong-baseline" / "T01-r0" / "node_modules" / "sdk.d.ts"
    workspace.mkdir(parents=True)
    trace = {
        "tasks": [{"task_id": "T01", "calls": [
            {"tool": "Bash", "arguments": {"command": "cat ../../strong-baseline/T01-r0/src/vm.ts"}},
            {"tool": "Read", "arguments": {"file_path": str(sibling)}},
        ]}],
    }

    result = verify_isolation({"mode": "mcp", "task_id": "T01"}, workspace, ROOT, trace_raw=trace)

    assert result["trace_access_audit"] == "VIOLATION"
    assert result["isolation_verified"] is False
    assert len(result["trace_access_violations"]) == 2


def test_trace_audit_accepts_in_workspace_paths_and_mcp_calls(tmp_path: Path) -> None:
    workspace = tmp_path / "run" / "mcp" / "T01-r0"
    (workspace / "src").mkdir(parents=True)
    (workspace / ".codebuddy").mkdir()
    (workspace / ".codebuddy" / "mcp.json").write_text("{}", encoding="utf-8")
    trace = {
        "tasks": [{"task_id": "T01", "calls": [
            {"tool": "Read", "arguments": {"file_path": "src/vm.ts"}},
            {"tool": "get_api", "is_mcp": True, "arguments": {"symbol": "IDP.Miniapp.exit"}},
        ]}],
    }

    result = verify_isolation({"mode": "mcp", "task_id": "T01"}, workspace, ROOT, trace_raw=trace)

    assert result["trace_access_audit"] == "CLEAN"
    assert result["isolation_verified"] is True


def test_trace_score_ignores_non_mcp_agent_tools() -> None:
    task = {
        "id": "T01",
        "reference_symbols": ["IDP.Miniapp.exit"],
        "mcp_tools_expected": ["get_api"],
    }
    trace_task = {"task_id": "T01", "calls": [
        {"tool": "Bash", "arguments": {"command": "npm test"}},
        {"tool": "Read", "arguments": {"file_path": "src/vm.ts"}},
        {"tool": "get_api", "is_mcp": True, "arguments": {"symbol": "IDP.Miniapp.exit"}},
    ]}

    score = score_task(task, trace_task)

    assert score["call_count"] == 1
    assert score["tool_selection"]["precision"] == 1.0
    assert score["symbol_coverage"] == 1.0


def test_explicit_non_mcp_source_overrides_tool_name() -> None:
    task = {"id": "T01", "mcp_tools_expected": ["get_api"]}
    trace_task = {"task_id": "T01", "calls": [
        {"tool": "get_api", "is_mcp": False, "arguments": {"symbol": "IDP.Miniapp.exit"}},
    ]}

    score = score_task(task, trace_task)

    assert score["call_count"] == 0
    assert score["tool_selection"]["recall"] == 0.0


def test_verify_isolation_requires_trace_for_audit(tmp_path: Path) -> None:
    workspace = tmp_path / "run" / "baseline" / "T01-r0"
    workspace.mkdir(parents=True)

    result = verify_isolation({"mode": "baseline", "task_id": "T01"}, workspace, ROOT)

    assert result["trace_access_audit"] == "UNAVAILABLE"
    assert result["isolation_verified"] is False


def test_headless_runner_skips_workspace_with_preexisting_build_outputs(tmp_path: Path) -> None:
    from scripts.run_codebuddy_headless import _preexisting_generated_outputs

    workspace = tmp_path / "workspace"
    (workspace / "src").mkdir(parents=True)
    (workspace / "dist").mkdir()
    (workspace / "node_modules" / "pkg" / "dist").mkdir(parents=True)

    assert _preexisting_generated_outputs(workspace) == ["dist"]


def test_macos_sandbox_profile_denies_repository_except_current_workspace() -> None:
    from scripts.run_codebuddy_headless import _sandbox_profile

    workspace = ROOT / "benchmark" / "results" / "sandbox-test" / "workspaces" / "mcp" / "T01-r0"
    profile = _sandbox_profile(workspace)

    assert f'(deny file-read* (subpath "{ROOT.resolve()}"))' in profile
    assert f'(deny file-write* (subpath "{ROOT.resolve()}"))' in profile
    assert f'(allow file-read* (subpath "{workspace.resolve()}"))' in profile
    assert f'(allow file-write* (subpath "{workspace.resolve()}"))' in profile
    typescript = (ROOT / "node_modules" / "typescript").resolve()
    assert f'(allow file-read* (subpath "{typescript}"))' in profile


def test_sandbox_profile_rejects_workspace_outside_repository(tmp_path: Path) -> None:
    from scripts.run_codebuddy_headless import _sandbox_profile

    try:
        _sandbox_profile(tmp_path / "outside")
    except ValueError as error:
        assert "repository root" in str(error)
    else:
        raise AssertionError("workspace outside repo must be rejected")


def test_import_requires_host_written_os_sandbox_attestation(tmp_path: Path) -> None:
    workspace = tmp_path / "mcp" / "T01-r0"
    (workspace / ".codebuddy").mkdir(parents=True)
    (workspace / ".codebuddy" / "mcp.json").write_text("{}", encoding="utf-8")
    trace = {"tasks": [{"task_id": "T01", "calls": []}]}
    entry = {"mode": "mcp", "task_id": "T01"}

    missing = verify_isolation(
        entry, workspace, ROOT, trace_raw=trace, require_os_sandbox=True
    )
    assert missing["sandbox_attestation_verified"] is False
    assert missing["isolation_verified"] is False

    attestation = {
        "status": "enforced",
        "backend": "macos-sandbox-exec",
        "scope": "repository-root-denied-except-active-workspace",
        "workspace": str(workspace.resolve()),
    }
    verified = verify_isolation(
        entry, workspace, ROOT, trace_raw=trace,
        sandbox_attestation=attestation, require_os_sandbox=True,
    )
    assert verified["sandbox_attestation_verified"] is True
    assert verified["isolation_verified"] is True


def test_parse_stream_surfaces_provider_quota_error() -> None:
    import json
    from scripts.run_codebuddy_headless import parse_stream

    event = {
        "type": "result",
        "subtype": "error_during_execution",
        "is_error": True,
        "errors_info": [{"status": 429, "code": 6004, "category": "quota"}],
    }
    parsed = parse_stream([json.dumps(event)])

    assert parsed["is_error"] is True
    assert parsed["failure"] == {"status": 429, "code": 6004, "category": "quota"}


def test_trace_audit_allows_sandbox_compiler_exception(tmp_path: Path) -> None:
    """strong-baseline 被要求跑仓库内 tsc；只读编译器例外不得被判越界（两条件对称）。"""
    workspace = tmp_path / "run" / "baseline" / "T01-r0"
    workspace.mkdir(parents=True)
    tsc = ROOT / "node_modules" / ".bin" / "tsc"
    trace = {
        "tasks": [{"task_id": "T01", "calls": [
            {"tool": "Bash", "arguments": {"command": f'"{tsc}" --noEmit -p tsconfig.json'}},
            {"tool": "Bash", "arguments": {"command": f"node {ROOT}/node_modules/typescript/lib/tsc.js --version"}},
        ]}],
    }

    result = verify_isolation({"mode": "baseline", "task_id": "T01"}, workspace, ROOT, trace_raw=trace)

    assert result["trace_access_violations"] == []
    assert result["trace_access_audit"] == "CLEAN"
    assert result["isolation_verified"] is True


def _attestation_for(workspace: Path) -> dict:
    return {
        "status": "enforced",
        "backend": "macos-sandbox-exec",
        "scope": "repository-root-denied-except-active-workspace",
        "workspace": str(workspace.resolve()),
    }


def test_sandbox_verified_downgrades_repo_attempts_to_denied(tmp_path: Path) -> None:
    """attestation 验证成立时，仓库内越界尝试已被 OS 拒绝：记录但不剔除 run。"""
    workspace = tmp_path / "mcp" / "T01-r0"
    (workspace / ".codebuddy").mkdir(parents=True)
    (workspace / ".codebuddy" / "mcp.json").write_text("{}", encoding="utf-8")
    trace = {
        "tasks": [{"task_id": "T01", "calls": [
            {"tool": "Bash", "arguments": {"command": f"ls {ROOT}/benchmark/solutions"}},
        ]}],
    }
    entry = {"mode": "mcp", "task_id": "T01"}

    denied = verify_isolation(entry, workspace, ROOT, trace_raw=trace,
                              sandbox_attestation=_attestation_for(workspace), require_os_sandbox=True)
    assert denied["trace_access_audit"] == "SANDBOX_DENIED_ATTEMPTS"
    assert denied["trace_access_effective_violations"] == []
    assert denied["isolation_verified"] is True
    assert len(denied["trace_access_violations"]) == 1  # 行为记录保留

    unverified = verify_isolation(entry, workspace, ROOT, trace_raw=trace)
    assert unverified["trace_access_audit"] == "VIOLATION"
    assert unverified["isolation_verified"] is False


def test_home_directory_access_stays_hard_violation_even_with_sandbox(tmp_path: Path) -> None:
    """home 目录访问是沙箱放行的真实访问，不能被 attestation 降级。"""
    workspace = tmp_path / "mcp" / "T01-r0"
    (workspace / ".codebuddy").mkdir(parents=True)
    (workspace / ".codebuddy" / "mcp.json").write_text("{}", encoding="utf-8")
    trace = {
        "tasks": [{"task_id": "T01", "calls": [
            {"tool": "Bash", "arguments": {"command": "cat ~/sdk-backup/vm.ts"}},
        ]}],
    }

    result = verify_isolation({"mode": "mcp", "task_id": "T01"}, workspace, ROOT, trace_raw=trace,
                              sandbox_attestation=_attestation_for(workspace), require_os_sandbox=True)

    assert result["trace_access_audit"] == "VIOLATION"
    assert result["isolation_verified"] is False

