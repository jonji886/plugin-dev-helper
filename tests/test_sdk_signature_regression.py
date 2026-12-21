"""SDK AST -> knowledge builder -> get_api signature regressions."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from knowledge_builder.builder import KnowledgeBuilder
from mcp_server.services.knowledge import KnowledgeService
from mcp_server.tools.get_api import register
from sdk_parser import SDKParser


class ToolRegistry:
    def tool(self, **kwargs):
        def decorate(func):
            self.get_api = func
            return func
        return decorate


class Telemetry:
    def guarded(self, name, build, **kwargs):
        return build()


def query(service, symbol, sdk_version=""):
    registry = ToolRegistry()
    container = SimpleNamespace(
        knowledge=service,
        settings=SimpleNamespace(max_candidates=5),
        telemetry=Telemetry(),
    )
    register(registry, container)
    return asyncio.run(registry.get_api(symbol, sdk_version))


def test_synthetic_signatures_survive_build_and_query(tmp_path):
    source = tmp_path / "fixture.d.ts"
    source.write_text(
        "declare function top(required: string, maybe?: number): Promise<string>;\n"
        "declare interface Host { send(data: string, origin?: string): Promise<void>; }\n",
        encoding="utf-8",
    )
    symbols = SDKParser(str(source)).parse()
    output = tmp_path / "knowledge"
    KnowledgeBuilder(str(output)).build(symbols)
    service = KnowledgeService(output)

    function = query(service, "top")
    assert function["return_type"] == "Promise<string>"
    assert function["signature"] == "top(required: string, maybe?: number)"
    assert [p["required"] for p in function["parameters"]] == [True, False]
    method = query(service, "Host.send")
    assert method["return_type"] == "Promise<void>"
    assert method["signature"] == "send(data: string, origin?: string)"
    assert [p["required"] for p in method["parameters"]] == [True, False]
    assert "origin?: string" in (output / "Host.md").read_text(encoding="utf-8")
    assert "Promise<string>" in (output / "top.md").read_text(encoding="utf-8")


def test_legacy_and_invalid_optionality_are_unknown_and_reload(tmp_path):
    source = tmp_path / "fixture.d.ts"
    source.write_text(
        "declare interface Host { send(data: string, origin?: string): void; }\n"
        "declare function top(value: string): void;\n",
        encoding="utf-8",
    )
    output = tmp_path / "knowledge"
    KnowledgeBuilder(str(output)).build(SDKParser(str(source)).parse())
    service = KnowledgeService(output)
    assert query(service, "Host.send")["parameters"][1]["required"] is False

    host_path = output / "Host.json"
    host = json.loads(host_path.read_text(encoding="utf-8"))
    params = host["methods"][0]["parameters"]
    params[0].pop("optional")
    params[1]["optional"] = "false"
    host_path.write_text(json.dumps(host), encoding="utf-8")
    top_path = output / "top.json"
    top = json.loads(top_path.read_text(encoding="utf-8"))
    top["parameters"][0].pop("optional")
    top.pop("returnType")
    top_path.write_text(json.dumps(top), encoding="utf-8")
    service.reload()

    method = query(service, "Host.send")
    assert [p["required"] for p in method["parameters"]] == [None, None]
    assert method["signature"].count("可选性未知") == 2
    assert "重建知识索引" in method["signature_warning"]
    function = query(service, "top")
    assert function["parameters"][0]["required"] is None
    assert function["return_type"] is None
    assert "可选性未知" in function["signature"]


def test_requested_version_is_checked_before_symbol_resolution(tmp_path):
    source = tmp_path / "fixture.d.ts"
    source.write_text("declare function top(): void;", encoding="utf-8")
    output = tmp_path / "knowledge"
    KnowledgeBuilder(str(output)).build(SDKParser(str(source)).parse())
    service = KnowledgeService(output)

    assert query(service, "top")["status"] == "ok"
    assert query(service, "top", "1.83.0")["status"] == "ok"
    missing_symbol = query(service, "missing", "1.83.0")
    assert missing_symbol["status"] == "not_found"
    assert missing_symbol["found"] is False

    for symbol in ("top", "missing"):
        result = query(service, symbol, "9.9.9")
        assert result["found"] is False
        assert result["status"] == "version_unavailable"
        assert result["symbol"] == symbol
        assert result["sdk_version"] == "9.9.9"
        assert result["available_versions"] == ["1.83.0"]
        assert result["results"] == []
        assert "signature" not in result


def test_requested_version_with_empty_knowledge_is_unavailable(tmp_path):
    service = KnowledgeService(tmp_path / "empty")
    result = query(service, "top", "1.83.0")
    assert result["found"] is False
    assert result["status"] == "version_unavailable"
    assert result["sdk_version"] == "1.83.0"
    assert result["available_versions"] == []
    assert query(service, "top")["status"] == "not_found"


def test_real_sdk_183_signatures(tmp_path):
    sdk_dir = Path(__file__).resolve().parents[1] / "node_modules/@manycore/idp-sdk"
    sdk_file = sdk_dir / "index.d.ts"
    if not sdk_file.exists():
        pytest.skip("installed SDK is unavailable")
    package = json.loads((sdk_dir / "package.json").read_text(encoding="utf-8"))
    assert package["version"] == "1.83.0"
    symbols = SDKParser(str(sdk_file)).parse()
    # Do not assume the namespace from the short name; verify the parsed SDK declaration.
    function = next(s for s in symbols if s.name == "findWardrobeListAsync")
    selected = [s for s in symbols if s.id in {
        "FrameHost", "View_2", "IDP.Miniapp.view", function.id
    }]
    assert len(selected) == 4
    output = tmp_path / "knowledge"
    KnowledgeBuilder(str(output)).build(selected)
    service = KnowledgeService(output)
    result = query(service, function.id)
    assert result["return_type"] == "Promise<CustomModelSimple[]>"
    method = query(service, "FrameHost.postMessage")
    assert method["signature"] == "postMessage(data: any, origin?: string)"
    assert [p["required"] for p in method["parameters"]] == [True, False]
    assert method["return_type"] == "void"
    nested = query(service, "IDP.Miniapp.view.defaultFrame.postMessage")
    assert nested["signature"] == method["signature"]
    assert [p["required"] for p in nested["parameters"]] == [True, False]
    assert nested["return_type"] == "void"
