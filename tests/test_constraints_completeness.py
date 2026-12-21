"""完整约束列表及截断元数据的 MCP 回归测试。"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp_server.rules.engine import SEVERITY_ORDER, SUPPORTED_COMPONENTS
from mcp_server.server import create_mcp_server
from tests.mcp_fixtures import build_fixture_container


class ConstraintsCompletenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.container = build_fixture_container(Path(cls._tmp.name))
        cls.mcp = create_mcp_server(cls.container.settings, cls.container)
        cls.engine = cls.container.kujiale_rules

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def call(self, **arguments):
        result = asyncio.run(self.mcp.call_tool("get_plugin_constraints", arguments))
        return result[1] if isinstance(result, tuple) else json.loads(result[0].text)

    def test_default_returns_complete_catalogue_and_key_rules(self):
        response = self.call()
        self.assertTrue(response["success"])
        data = response["data"]
        items = data["constraints"]
        ids = [item["rule_id"] for item in items]
        catalogue = self.engine.rules()
        self.assertGreater(len(catalogue), 8)
        self.assertEqual(set(ids), {rule.id for rule in catalogue})
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(data["total_count"], len(catalogue))
        self.assertFalse(data["truncated"])
        self.assertTrue({"KJL-UI-001", "KJL-VM-001", "KJL-VM-002",
                         "KJL-VM-003", "KJL-NET-001", "KJL-NET-002"} <= set(ids))
        self.assertEqual([SEVERITY_ORDER[item["severity"]] for item in items],
                         sorted(SEVERITY_ORDER[item["severity"]] for item in items))
        self.assertEqual(data, self.call()["data"])
        self.assertTrue(data["required_patterns"])
        self.assertTrue(data["references"])

    def test_component_boundaries_and_communication_category(self):
        for component in sorted(SUPPORTED_COMPONENTS):
            with self.subTest(component=component):
                data = self.call(component=component)["data"]
                expected = {rule.id for rule in self.engine.rules()
                            if rule.matches_scope(component)}
                self.assertEqual({item["rule_id"] for item in data["constraints"]}, expected)
                self.assertEqual(data["total_count"], len(expected))
                self.assertFalse(data["truncated"])
        communication = self.call(component="communication")["data"]["constraints"]
        self.assertTrue({"KJL-COMM-001", "KJL-COMM-002", "KJL-COMM-003"} <=
                        {item["rule_id"] for item in communication})

    def test_task_ranks_without_losing_general_rules(self):
        plain = self.call(component="all")["data"]
        task = "HTTPS 外部服务"
        relevant = self.call(component="all", task=task)["data"]
        ids = [item["rule_id"] for item in relevant["constraints"]]
        self.assertEqual(set(ids), {item["rule_id"] for item in plain["constraints"]})
        self.assertEqual(ids, [rule.id for rule in self.engine.query("all", task, limit=1000)])
        self.assertLess(ids.index("KJL-NET-002"), ids.index("KJL-VM-003"))
        self.assertEqual(relevant["total_count"], len(ids))
        self.assertFalse(relevant["truncated"])

    def test_bounded_response_reports_actual_truncation(self):
        with patch("mcp_server.tools.get_plugin_constraints.MAX_CONSTRAINTS", 3):
            data = self.call()["data"]
        self.assertEqual(len(data["constraints"]), 3)
        self.assertEqual(data["total_count"], len(self.engine.rules()))
        self.assertTrue(data["truncated"])
        self.assertEqual([item["rule_id"] for item in data["constraints"]],
                         [rule.id for rule in self.engine.query(limit=3)])

    def test_existing_error_boundaries(self):
        unsupported = self.call(platform="other")
        self.assertEqual(unsupported["status"], "not_supported")
        self.assertEqual(unsupported["data"]["constraints"], [])
        invalid = self.call(component="not-a-component")
        self.assertEqual(invalid["status"], "error")
        self.assertEqual(invalid["error_type"], "ValueError")


if __name__ == "__main__":
    unittest.main()
