"""Fail-closed checks for partial or version-unknown API validation."""
import asyncio
from mcp_server.server import create_mcp_server
from tests.mcp_fixtures import build_fixture_container


def call(server, args):
    value = asyncio.run(server.call_tool('validate_api_usage', args))
    return value[1]


def test_oversized_code_is_not_reported_as_valid(tmp_path):
    container = build_fixture_container(tmp_path)
    server = create_mcp_server(container.settings, container)
    code = ' ' * container.settings.max_code_chars + 'IDP.NoSuch.bad();'
    result = call(server, {'code': code})
    assert result['status'] == 'error'
    assert result['error_type'] == 'code_too_long'
    assert result['valid'] is False
    assert result['truncated'] is True


def test_unknown_version_is_not_reported_as_valid(tmp_path):
    container = build_fixture_container(tmp_path)
    server = create_mcp_server(container.settings, container)
    result = call(server, {'code': 'IDP.Miniapp.exit();', 'sdk_version': '9.99.0'})
    assert result['status'] == 'version_unavailable'
    assert result['valid'] is False
    assert '1.83.0' in result['available_versions']
