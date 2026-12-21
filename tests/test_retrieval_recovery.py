"""检索后端故障降级、退避和恢复的 MCP 回归测试。"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from mcp_server.server import create_mcp_server
from mcp_server.services.retrieval import RetrievalService, RetrievalUnavailable
from tests.mcp_fixtures import build_fixture_container


class RetrievalRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.container = build_fixture_container(Path(self.tmp.name))
        self.service = self.container.retrieval
        self.mcp = create_mcp_server(self.container.settings, self.container)
        self.clock = 100.0
        clock_patch = patch("mcp_server.services.retrieval.monotonic", side_effect=lambda: self.clock)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)
        overview_patch = patch.object(self.service, "_boost_overview", return_value=False)
        overview_patch.start()
        self.addCleanup(overview_patch.stop)

    def call(self, query="IDP.Miniapp.exit"):
        async def invoke():
            result = await self.mcp.call_tool("search_docs", {"query": query})
            if isinstance(result, tuple) and len(result) > 1:
                return result[1]
            return json.loads(result[0].text)
        return asyncio.run(invoke())

    def test_search_failure_fallback_backoff_and_recovery(self):
        broken = Mock()
        broken.count.return_value = 1
        broken.search_hybrid.side_effect = RuntimeError("secret model path /private/token")
        healthy = Mock()
        healthy.count.return_value = 1
        healthy.search_hybrid.return_value = [{"id": "IDP.Miniapp.exit", "document": "test", "hybrid_score": 1}]
        with patch("vector_store.VectorStore", side_effect=[broken, healthy]) as factory:
            self.assertTrue(self.service.is_available())
            first = self.call()
            second = self.call()
            self.assertEqual(first["mode"], "keyword_fallback")
            self.assertEqual(first["fallback_reason"], "search_unavailable")
            self.assertEqual(first["status"], "ok")
            self.assertTrue(first["results"])
            self.assertNotIn("secret", json.dumps(first))
            self.assertEqual(second["fallback_reason"], "search_unavailable")
            self.assertEqual(factory.call_count, 1)
            self.assertEqual(broken.search_hybrid.call_count, 1)
            self.clock += self.service._RETRY_SECONDS
            recovered = self.call()
            self.assertEqual(recovered["mode"], "hybrid")
            self.assertEqual(recovered["status"], "ok")
            self.assertNotIn("fallback_reason", recovered)
            self.assertEqual(factory.call_count, 2)

    def test_empty_index_rechecked_after_backoff(self):
        store = Mock()
        store.count.side_effect = [0, 1]
        store.search_hybrid.return_value = []
        with patch("vector_store.VectorStore", return_value=store) as factory:
            first = self.call("missing-unlikely-query")
            self.assertEqual(first["mode"], "keyword_fallback")
            self.assertEqual(first["fallback_reason"], "index_empty")
            self.assertEqual(first["status"], "not_found")
            self.call()
            self.assertEqual(store.count.call_count, 1)
            self.clock += self.service._RETRY_SECONDS
            self.assertEqual(self.call()["mode"], "hybrid")
            self.assertEqual(store.count.call_count, 2)
            self.assertEqual(factory.call_count, 1)

    def test_initialization_failure_retries_without_leaking_details(self):
        store = Mock()
        store.count.return_value = 1
        store.search_hybrid.return_value = []
        with patch("vector_store.VectorStore", side_effect=[OSError("private path"), store]) as factory:
            first = self.call()
            self.assertEqual(first["fallback_reason"], "index_unavailable")
            self.assertNotIn("private path", json.dumps(first))
            self.call()
            self.assertEqual(factory.call_count, 1)
            self.clock += self.service._RETRY_SECONDS
            self.assertEqual(self.call()["mode"], "hybrid")
            self.assertEqual(factory.call_count, 2)

    def test_data_error_is_not_reported_as_fallback(self):
        store = Mock()
        store.count.return_value = 1
        store.search_hybrid.side_effect = ValueError("sensitive bad record")
        with patch("vector_store.VectorStore", return_value=store):
            result = self.call()
        self.assertEqual(result["status"], "error")
        self.assertNotEqual(result.get("mode"), "keyword_fallback")
        self.assertNotIn("sensitive", json.dumps(result))
        self.assertTrue(self.service.is_available())

    def test_keyword_data_io_error_is_not_backend_failure(self):
        store = Mock()
        store.count.return_value = 1
        def _keyword_search():
            raise OSError("sensitive document failure")
        store.search_hybrid.side_effect = lambda *args, **kwargs: _keyword_search()
        with patch("vector_store.VectorStore", return_value=store):
            result = self.call()
        self.assertEqual(result["status"], "error")
        self.assertNotEqual(result.get("mode"), "keyword_fallback")
        self.assertNotIn("sensitive", json.dumps(result))

    def test_enrichment_error_is_not_swallowed(self):
        store = Mock()
        store.count.return_value = 1
        store.search_hybrid.return_value = [{"id": "IDP.Miniapp.exit", "hybrid_score": "bad"}]
        with patch("vector_store.VectorStore", return_value=store):
            result = self.call()
        self.assertEqual(result["status"], "error")
        self.assertNotEqual(result.get("mode"), "keyword_fallback")
        self.assertTrue(self.service.is_available())

    def test_existing_eval_force_unavailable_is_compatible(self):
        from scripts.run_mcp_eval import McpEvaluator

        evaluator = McpEvaluator.__new__(McpEvaluator)
        evaluator.container = self.container
        evaluator.mcp = self.mcp
        evaluator.repeat = 2
        case = {
            "id": "MCP-D10", "tool": "search_docs",
            "arguments": {"query": "IDP.Miniapp.exit"},
            "force": {"retrieval_available": False},
            "expect": {"equals": {"mode": "keyword_fallback"}},
        }
        result = asyncio.run(evaluator.run_case(case))
        self.assertTrue(result["passed"], result["failures"])
        self.assertEqual(result["determinism"], 1.0)

    def test_concurrent_failures_only_attempt_backend_once(self):
        service = RetrievalService("unused", "unused")
        store = Mock()
        store.count.return_value = 1
        store.search_hybrid.side_effect = RuntimeError("failure")
        def request(_):
            if service.is_available():
                try:
                    service.search("query", 5, boost_overview=False)
                except RetrievalUnavailable:
                    pass
        with patch("vector_store.VectorStore", return_value=store) as factory:
            with ThreadPoolExecutor(max_workers=8) as executor:
                list(executor.map(request, range(30)))
            self.assertEqual(factory.call_count, 1)
            self.assertEqual(store.search_hybrid.call_count, 1)


if __name__ == "__main__":
    unittest.main()
