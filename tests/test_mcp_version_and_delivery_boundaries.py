"""Explicitly requested versions must not fall back to another SDK."""
import asyncio
from mcp_server.server import create_mcp_server
from tests.mcp_fixtures import build_fixture_container


def invoke(server, name, args):
    return asyncio.run(server.call_tool(name, args))[1]


def test_search_rejects_unknown_sdk_without_returning_unversioned_docs(tmp_path):
    container = build_fixture_container(tmp_path)
    server = create_mcp_server(container.settings, container)
    result = invoke(server, 'search_docs', {'query':'工具插件', 'sdk_version':'9.99.0'})
    assert result['status'] == 'version_unavailable'
    assert result['results'] == []
    assert '1.83.0' in result['available_versions']


def test_local_project_validation_reports_skipped_build(tmp_path):
    container = build_fixture_container(tmp_path)
    root = tmp_path / 'plugin'
    root.mkdir()
    (root / 'manifest.json').write_text('{"name":"x","version":"1","frame":"ui.html","main":"vm.js"}')
    (root / 'package.json').write_text('{"scripts":{"start":"node server.js"}}')
    (root / 'ui.html').write_text('<html></html>')
    (root / 'vm.js').write_text('IDP.Miniapp.exit();')
    server = create_mcp_server(container.settings, container)
    result = invoke(server, 'validate_plugin_project', {'project_dir': str(root)})
    assert result['typecheck_status'] == 'SKIPPED'
    assert result['build_status'] == 'NOT_RUN'


def test_project_validation_rejects_unknown_version(tmp_path):
    container = build_fixture_container(tmp_path)
    server = create_mcp_server(container.settings, container)
    result = invoke(server, 'validate_plugin_project', {'project_dir': str(tmp_path), 'sdk_version': '9.99.0'})
    assert result['status'] == 'version_unavailable'
    assert result['valid'] is False
