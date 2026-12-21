"""版本限定查询：隔离同名符号，区分来源与示例的版本证据。"""

from __future__ import annotations

import asyncio
import json

import pytest

from mcp_server.server import create_mcp_server
from tests.mcp_fixtures import build_fixture_container


@pytest.fixture
def setup(tmp_path):
    container = build_fixture_container(tmp_path)
    server = create_mcp_server(container.settings, container)
    return container, server


def call(server, tool, arguments):
    result = asyncio.run(server.call_tool(tool, arguments))
    payload = result[1] if isinstance(result, tuple) else result[0].text
    return json.loads(payload) if isinstance(payload, str) else payload


def add_versions(container):
    knowledge = container.knowledge
    index = list(knowledge.index())
    for version, field in [("1.83.0", "oldField"), ("2.0", "newField")]:
        unit = {"id": "IDP.Shared", "name": "Shared", "type": "interface",
                "sdkVersion": version, "aliases": ["Shared"],
                "properties": [{"name": field, "type": "string"}]}
        filename = f"shared-{version}.json"
        (knowledge.knowledge_dir / filename).write_text(json.dumps(unit), encoding="utf-8")
        markdown = f"shared-{version}.md"
        (knowledge.knowledge_dir / markdown).write_text(
            f"# IDP.Shared\n```typescript\nIDP.Shared.{field}();\n```\n", encoding="utf-8"
        )
        index.append({**unit, "jsonFile": filename, "mdFile": markdown})
    index.append({"id": "IDP.OnlyOld", "name": "OnlyOld", "type": "interface",
                  "sdkVersion": "1.83.0", "aliases": ["OnlyOld"]})
    knowledge.index_path.write_text(json.dumps(index), encoding="utf-8")
    knowledge.reload()


@pytest.mark.parametrize("tool,arguments", [
    ("get_type", {"name": "MiniappUploadDataOption"}),
    ("get_examples", {"symbol": "IDP.Miniapp.exit"}),
])
def test_unavailable_version_and_empty_index(setup, tool, arguments):
    container, server = setup
    result = call(server, tool, {**arguments, "sdk_version": "missing"})
    assert result["status"] == "version_unavailable"
    assert result["found"] is False
    assert result["requested_sdk_version"] == "missing"
    assert result["available_sdk_versions"] == ["1.83.0"]
    container.knowledge.index_path.write_text("[]", encoding="utf-8")
    container.knowledge.reload()
    result = call(server, tool, {**arguments, "sdk_version": "1.83.0"})
    assert result["status"] == "version_unavailable"
    assert result["available_sdk_versions"] == []
    assert result["found"] is False


def test_type_version_isolation_and_unversioned_compatibility(setup):
    container, server = setup
    add_versions(container)
    for version, field in [("1.83.0", "oldField"), ("2.0", "newField")]:
        for name in ("IDP.Shared", "Shared"):
            result = call(server, "get_type", {"name": name, "sdk_version": version})
            assert result["status"] == "ok"
            assert result["sdk_version"] == version
            assert [item["name"] for item in result["fields"]] == [field]
    missing = call(server, "get_type", {"name": "IDP.OnlyOld", "sdk_version": "2.0"})
    assert missing["found"] is False
    assert missing["status"] == "not_found"
    assert all(item["sdk_version"] == "2.0" for item in missing["candidate_symbols"])
    old_behavior = call(server, "get_type", {"name": "IDP.Shared"})
    assert old_behavior["found"] is True
    assert old_behavior["sdk_version"] == "2.0"


def test_examples_version_evidence_and_cross_version_symbol(setup):
    container, server = setup
    add_versions(container)
    result = call(server, "get_examples", {"symbol": "IDP.Miniapp.exit", "sdk_version": "1.83.0"})
    assert result["found"] is True
    assert result["examples"][0]["verified_source"] is True
    assert result["examples"][0]["version_verified"] is False
    for version, field in [("1.83.0", "oldField"), ("2.0", "newField")]:
        shared = call(server, "get_examples", {"symbol": "IDP.Shared", "sdk_version": version})
        assert shared["found"] is True
        assert field in shared["examples"][0]["code"]
        assert shared["examples"][0]["version_verified"] is False
    unversioned = call(server, "get_examples", {"symbol": "IDP.Miniapp.exit"})
    assert unversioned["found"] is True
    assert "version_verified" not in unversioned["examples"][0]
    # A generic document mentions the old-only symbol; it must not imply v2 support.
    (container.settings.rag_docs_path / "other.md").write_text(
        "IDP.OnlyOld\n```typescript\nIDP.OnlyOld();\n```\n", encoding="utf-8"
    )
    result = call(server, "get_examples", {"symbol": "IDP.OnlyOld", "sdk_version": "2.0"})
    assert result["found"] is False
    assert result["status"] == "not_found"
    assert result["examples"] == []


def test_examples_explicit_version_metadata(setup, monkeypatch):
    container, server = setup
    monkeypatch.setattr(container.examples, "find", lambda *args, **kwargs: [
        {"code": "one", "verified_source": True, "sdk_version": "1.83.0"},
        {"code": "two", "verified_source": True, "sdk_version": "2.0"},
        {"code": "unknown", "verified_source": True},
    ])
    result = call(server, "get_examples", {"symbol": "IDP.Miniapp.exit", "sdk_version": "1.83.0"})
    assert [(e["code"], e["version_verified"]) for e in result["examples"]] == [
        ("one", True), ("unknown", False)
    ]
