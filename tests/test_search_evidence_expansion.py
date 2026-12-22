"""检索证据扩展的真实行为测试。

要点：扩展只能补充「索引里真实存在」的直接依赖，不得推断新符号，
不得重复主结果，不得突破上限，且必须遵守版本过滤。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pytestmark = pytest.mark.skipif(
    not (ROOT / "data" / "knowledge" / "_index.json").is_file(),
    reason="需要已构建的知识库（data/knowledge）；先运行 scripts/run_pipeline.py。CI 中本测试在知识流水线后执行。",
)

from mcp_server.services.evidence import expand_evidence  # noqa: E402


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(scope="module")
def server():
    from dataclasses import replace

    from mcp_server.config import get_mcp_settings
    from mcp_server.server import create_mcp_server

    settings = replace(get_mcp_settings(), telemetry_enabled=False)
    mcp = create_mcp_server(settings)
    return mcp, mcp._tool_manager._tools  # type: ignore[attr-defined]


def _call(tools, name, **kwargs):
    result = tools[name].fn(**kwargs)
    if asyncio.iscoroutine(result):
        result = _run(result)
    return result


def _index_ids() -> set[str]:
    entries = json.loads((ROOT / "data" / "knowledge" / "_index.json").read_text(encoding="utf-8"))
    return {str(entry.get("id")) for entry in entries}


def test_expansion_returns_real_dependencies(server):
    _, tools = server
    payload = _call(tools, "search_docs", query="IBomPlankGroove 相关类型依赖", top_k=3)
    related = payload.get("related_evidence") or []
    assert related, "命中带引用的类型时应带回依赖证据"
    known = _index_ids()
    primary = {item["symbol"] for item in payload.get("results") or []}
    for item in related:
        assert item["symbol"] in known, f"扩展出索引中不存在的符号：{item['symbol']}"
        assert item["symbol"] not in primary
        assert item["evidence"]["role"] == "dependency"
        assert item["evidence"]["parent_symbol"]
        assert item["evidence"]["depth"] == 1
        assert item["sdk_version"] == "1.83.0"


def test_expansion_respects_limit(server):
    _, tools = server
    payload = _call(tools, "search_docs", query="IBomPlankGroove 依赖", top_k=3)
    assert len(payload.get("related_evidence") or []) <= 3
    assert payload.get("related_count") == len(payload.get("related_evidence") or [])


def test_expansion_disabled_by_zero_limit():
    knowledge = type("K", (), {"get_entry": lambda self, symbol: None})()
    assert expand_evidence(knowledge, [{"symbol": "X"}], limit=0) == []


def test_expansion_skips_unknown_ids_and_expands_functions_not_documents():
    fake_entries = {
        "T": {"id": "T", "name": "T", "type": "interface", "sdkVersion": "1.83.0",
              "references": ["MISSING", "R"], "namespace": ""},
        "R": {"id": "R", "name": "R", "type": "interface", "sdkVersion": "1.83.0",
              "references": [], "namespace": ""},
        "F": {"id": "F", "name": "F", "type": "function", "sdkVersion": "1.83.0",
              "references": ["R"], "namespace": "IDP"},
        "D": {"id": "D", "name": "D", "type": "document", "sdkVersion": "",
              "references": ["R"], "namespace": ""},
    }

    class FakeKnowledge:
        def get_entry(self, symbol):
            return fake_entries.get(symbol)

        def markdown(self, entry):
            return f"docs for {entry['id']}"

    # 索引里没有的引用不补：宁可少给，也不给错。
    assert [item["symbol"] for item in expand_evidence(FakeKnowledge(), [{"symbol": "T"}], limit=5)] == ["R"]
    # 函数展开：参数/返回类型就是「怎么调用」的证据。
    assert [item["symbol"] for item in expand_evidence(FakeKnowledge(), [{"symbol": "F"}], limit=5)] == ["R"]
    # 文档不展开：它不是可核对的符号。
    assert expand_evidence(FakeKnowledge(), [{"symbol": "D"}], limit=5) == []


def test_expansion_respects_version_filter():
    entries = {
        "T": {"id": "T", "type": "interface", "sdkVersion": "1.83.0",
              "references": ["OLD", "NEW"], "namespace": ""},
        "OLD": {"id": "OLD", "type": "interface", "sdkVersion": "1.82.0", "namespace": ""},
        "NEW": {"id": "NEW", "type": "interface", "sdkVersion": "1.83.0", "namespace": ""},
    }

    class FakeKnowledge:
        def get_entry(self, symbol):
            return entries.get(symbol)

        def markdown(self, entry):
            return entry["id"]

    expanded = expand_evidence(FakeKnowledge(), [{"symbol": "T"}], limit=5, sdk_version="1.83.0")
    assert [item["symbol"] for item in expanded] == ["NEW"]


def test_unsupported_version_returns_no_expansion(server):
    _, tools = server
    payload = _call(tools, "search_docs", query="IBomPlankGroove 依赖",
                    top_k=3, sdk_version="1.84.11")
    assert payload["status"] == "version_unavailable"
    assert payload["results"] == []
    assert payload.get("related_evidence") in (None, [])


def test_unmatched_query_has_no_expansion(server):
    _, tools = server
    payload = _call(tools, "search_docs", query="zzzz-not-a-real-symbol-qqq", top_k=3)
    assert payload.get("related_evidence") in (None, [])
