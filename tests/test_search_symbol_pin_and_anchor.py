"""符号固定与文档锚定的真实行为测试。

两条规则都必须在「只补充、不虚构」的边界内：
- 符号固定只认索引内精确/唯一命中，歧义或查不到就不动；
- 文档锚定只在流程类问题上补「最相关的一篇」，且预算不变。
"""

from __future__ import annotations

import asyncio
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

from mcp_server.services.doc_anchor import anchor_document, has_process_intent  # noqa: E402
from mcp_server.services.symbol_pin import find_symbol_candidates, pin_symbols  # noqa: E402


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


def test_qualified_symbol_is_pinned_first(server):
    _, tools = server
    payload = _call(tools, "search_docs", top_k=5,
                    query="IDP.DB.Methods.getWardrobeAsync 依赖哪些类型或符号")
    symbols = [item["symbol"] for item in payload["results"]]
    assert symbols[0] == "IDP.DB.Methods.getWardrobeAsync"
    assert payload["results"][0].get("pinned") is True


def test_conceptual_query_is_not_pinned(server):
    _, tools = server
    payload = _call(tools, "search_docs", top_k=5, query="UI 和 VM 怎么通信")
    assert not any(item.get("pinned") for item in payload["results"])


def test_pin_does_not_change_result_budget(server):
    _, tools = server
    payload = _call(tools, "search_docs", top_k=3,
                    query="IDP.Miniapp.exit 和 IBomPlankGroove 有什么关系")
    assert len(payload["results"]) <= 3


def test_unknown_symbol_is_ignored():
    class FakeKnowledge:
        def resolve(self, token):
            class R:
                found = False
                match_type = "none"
                entry = None
            return R()

    assert find_symbol_candidates("IDP.Nope.notARealApi 怎么用", FakeKnowledge()) == []


def test_ambiguous_symbol_is_not_pinned():
    class FakeKnowledge:
        def resolve(self, token):
            class R:
                found = False
                match_type = "ambiguous"
                entry = None
            return R()

    assert find_symbol_candidates("deleteItemAsync 怎么用", FakeKnowledge()) == []


def test_pin_creates_item_when_missing():
    class FakeKnowledge:
        def resolve(self, token):
            class R:
                found = True
                match_type = "exact"
                entry = {"id": "IDP.Foo.bar", "name": "bar", "type": "function", "namespace": "IDP.Foo"}
            return R()

        def get_entry(self, symbol):
            return {"id": symbol, "name": "bar", "type": "function", "namespace": "IDP.Foo"}

        def markdown(self, entry):
            return "doc"

    items = [{"symbol": "OTHER", "type": "function", "content": "x"}]
    pinned = pin_symbols(FakeKnowledge(), "IDP.Foo.bar 怎么用", items, limit=2)
    assert pinned[0]["symbol"] == "IDP.Foo.bar"
    assert len(pinned) == len(items)


def test_process_intent_detection():
    assert has_process_intent("插件窗口怎么支持最小化")
    assert has_process_intent("方案导出 JSON 的流程是什么")
    assert not has_process_intent("IBomPlankGroove 依赖哪些类型")


def test_document_anchor_replaces_weakest_item(server):
    from mcp_server.services.knowledge import KnowledgeService

    knowledge = KnowledgeService(ROOT / "data" / "knowledge")
    items = [{"symbol": "X", "type": "function", "content": "x"} for _ in range(5)]
    anchored = anchor_document(knowledge, "UI 和 VM 之间怎么通信？", items)
    assert len(anchored) == len(items)
    assert anchored[-1]["type"] == "document"
    assert anchored[-1]["evidence"]["role"] == "document_anchor"


def test_document_anchor_skipped_without_process_intent(server):
    from mcp_server.services.knowledge import KnowledgeService

    knowledge = KnowledgeService(ROOT / "data" / "knowledge")
    items = [{"symbol": "X", "type": "function", "content": "x"}]
    assert anchor_document(knowledge, "IBomPlankGroove", items) == items


def test_document_anchor_skipped_when_already_best(server):
    from mcp_server.services.knowledge import KnowledgeService
    from mcp_server.services.doc_anchor import _doc_score, _query_grams

    knowledge = KnowledgeService(ROOT / "data" / "knowledge")
    query = "UI 和 VM 之间怎么通信？"
    grams = _query_grams(query)
    docs = [e for e in knowledge.index() if e.get("type") == "document"]
    best = max(docs, key=lambda e: _doc_score(grams, knowledge.markdown(e)))
    items = [{"symbol": best["id"], "type": "document", "content": "x"}]
    assert anchor_document(knowledge, query, items) == items
