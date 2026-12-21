"""MCP Tool 注册入口。"""

from mcp_server.tools import (
    get_api,
    get_examples,
    get_related_symbols,
    get_plugin_constraints,
    get_plugin_scaffold,

    get_type,
    search_docs,
    validate_api_usage,
    validate_plugin_project,
)

TOOL_MODULES = (
    search_docs,
    get_api,
    get_type,
    get_related_symbols,
    get_examples,
    validate_api_usage,
    get_plugin_constraints,
    get_plugin_scaffold,
    validate_plugin_project,

)

__all__ = ["register_tools", "TOOL_MODULES"]


def register_tools(mcp, container, *, project_validation_enabled: bool = True) -> None:
    for module in TOOL_MODULES:
        if module is validate_plugin_project and not project_validation_enabled:
            continue
        module.register(mcp, container)
