"""Public MCP must not expose server-local project path validation."""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from mcp_server.config import get_mcp_settings
from mcp_server.server import create_mcp_server
from tests.mcp_fixtures import build_fixture_container


def test_public_profile_excludes_local_path_validator(tmp_path):
    container = build_fixture_container(tmp_path)
    settings = replace(container.settings, project_validation_enabled=False)
    server = create_mcp_server(settings, container)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert len(names) == 8
    assert "validate_plugin_project" not in names
    assert "get_plugin_constraints" in names
    with pytest.raises(Exception):
        asyncio.run(server.call_tool("validate_plugin_project", {"project_dir": "/"}))


def test_local_profile_keeps_project_validator(tmp_path):
    container = build_fixture_container(tmp_path)
    server = create_mcp_server(container.settings, container)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "validate_plugin_project" in names
    assert len(names) == 9


def test_public_profile_configured_by_environment(monkeypatch):
    monkeypatch.setenv("MCP_PROJECT_VALIDATION_ENABLED", "false")
    assert get_mcp_settings().project_validation_enabled is False


def test_defaults_are_local_and_wildcard_host_disables_project_validation(monkeypatch):
    monkeypatch.delenv("MCP_HOST", raising=False)
    monkeypatch.delenv("MCP_PROJECT_VALIDATION_ENABLED", raising=False)
    local = get_mcp_settings()
    assert local.host == "127.0.0.1"
    assert local.project_validation_enabled is True
    monkeypatch.setenv("MCP_HOST", "0.0.0.0")
    assert get_mcp_settings().project_validation_enabled is False
