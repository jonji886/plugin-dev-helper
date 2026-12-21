"""validate_plugin_project：对完整插件工程做确定性项目级校验。

组合结构 / manifest / 平台规则 / API 用法 / 构建校验，返回结构化 Issue 列表。
不依赖 LLM Judge；宿主运行相关项显式标记 HOST_VALIDATION_REQUIRED。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field


def register(mcp, container) -> None:
    settings = container.settings

    @mcp.tool(
        name="validate_plugin_project",
        description=(
            "对本机插件工程做静态校验：manifest / 结构 / 平台规则 / API 用法；可选类型检查，不执行项目构建。"
            "返回结构化 issue 列表（含 severity、category、code、file、line、evidence、suggested_fix）。"
            "确定性规则优先在本地校验；CORS / OPTIONS / HTTP 探活等宿主项标记 HOST_VALIDATION_REQUIRED。"
        ),
    )
    async def validate_plugin_project(
        project_dir: Annotated[str, Field(description="插件工程根目录的绝对路径")],
        sdk_version: Annotated[str, Field(description="目标 SDK 版本，例如 1.83.0；留空表示不校验版本")] = "",
    ) -> dict[str, Any]:
        def build() -> dict:
            if sdk_version:
                available = container.knowledge.sdk_versions()
                if sdk_version not in available:
                    return {"status": "version_unavailable", "valid": False, "issues": [],
                            "sdk_version": sdk_version, "available_versions": available,
                            "message": "目标 SDK 版本未收录，无法进行项目校验。"}
            root = Path(project_dir)
            if not root.exists() or not root.is_dir():
                return {
                    "status": "error",
                    "error_type": "invalid_project_dir",
                    "message": f"工程目录不存在或不是目录：{project_dir}",
                    "valid": False,
                    "issues": [],
                }
            validator = container.project_validator
            if sdk_version:
                validator = validator.__class__(
                    validator.knowledge, validator.rules, sdk_version=sdk_version, tsc_cmd=validator.tsc_cmd
                )
            result = validator.validate_project(root)
            payload = result.as_dict()
            codes = {issue.code for issue in result.issues}
            if not validator.tsc_cmd or not (root / "tsconfig.json").exists():
                typecheck_status = "SKIPPED"
            elif "BUILD_RUN_ERROR" in codes:
                typecheck_status = "ERROR"
            elif "BUILD_FAILED" in codes:
                typecheck_status = "FAILED"
            else:
                typecheck_status = "PASSED"
            payload["typecheck_status"] = typecheck_status
            payload["build_status"] = "NOT_RUN"
            if payload["error_count"] > 0:
                # 确定性 CRITICAL/HIGH 违规优先于作用域不确定性：已知不可交付就是 invalid，
                # 覆盖不完整只降低「通过」声明的可信度，不软化确定性结论。
                payload["status"] = "invalid"
                payload["message"] = (
                    f"发现 {payload['error_count']} 个错误 / 共 {payload['issue_count']} 条问题，请按要求修复后复核。"
                )
                if not result.validation_complete:
                    payload["message"] += (
                        f"另有 {payload['incomplete_count']} 项源码作用域/依赖无法确认，修复后仍需复核覆盖面。"
                    )
            elif not result.validation_complete:
                payload["status"] = "incomplete"
                payload["message"] = (
                    f"校验不完整：有 {payload['incomplete_count']} 项源码作用域/依赖无法确认；"
                    "不能将该结果视为通过，需补齐入口映射或人工复核。"
                )
            elif not result.valid:
                payload["status"] = "invalid"
                payload["message"] = (
                    f"发现 {payload['error_count']} 个错误 / 共 {payload['issue_count']} 条问题，请按要求修复后复核。"
                )
            else:
                payload["status"] = "ok"
                payload["message"] = "项目校验通过（本地静态）。"
            return payload

        return container.telemetry.guarded(
            "validate_plugin_project", build, query=Path(project_dir).name
        )
