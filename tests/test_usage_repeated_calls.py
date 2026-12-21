"""同一 SDK 符号的各调用点应分别检查参数。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mcp_server.services.validator import UsageValidator
from tests.mcp_fixtures import build_fixture_container


class RepeatedUsageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        container = build_fixture_container(Path(cls._tmp.name))
        cls.validator = UsageValidator(container.knowledge)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_valid_then_invalid_reports_second_call_line(self):
        code = (
            'IDP.Miniapp.uploadDataAsync({ miniappId: "1", data: "x" });\n'
            'IDP.Miniapp.uploadDataAsync({ miniappId: "1", dat: "x" });'
        )
        result = self.validator.validate(code)
        self.assertFalse(result["valid"])
        self.assertEqual(result["checked_symbols"], ["IDP.Miniapp.uploadDataAsync"])
        self.assertEqual([(issue["type"], issue["line"]) for issue in result["issues"]],
                         [("unknown_parameter", 2)])

    def test_each_bad_call_has_its_own_line(self):
        code = (
            'IDP.Miniapp.uploadDataAsync({ miniappId: "1", dat: "x" });\n'
            '// skipped comment\n'
            'IDP.Miniapp.uploadDataAsync({ miniappId: "1", data: "x" });\n'
            'IDP.Miniapp.uploadDataAsync({ miniappId: "1", dat: "y" });'
        )
        result = self.validator.validate(code)
        self.assertEqual([(issue["type"], issue["line"]) for issue in result["issues"]],
                         [("unknown_parameter", 1), ("unknown_parameter", 4)])

    def test_repeated_valid_calls_have_no_issues(self):
        code = 'IDP.Miniapp.uploadDataAsync({ miniappId: "1", data: "x" });\n' * 2
        result = self.validator.validate(code)
        self.assertTrue(result["valid"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["checked_symbols"], ["IDP.Miniapp.uploadDataAsync"])

    def test_reference_before_call_and_missing_argument(self):
        code = 'const fn = IDP.Miniapp.uploadDataAsync;\nIDP.Miniapp.uploadDataAsync();'
        result = self.validator.validate(code)
        self.assertEqual([(issue["type"], issue["line"]) for issue in result["issues"]],
                         [("missing_required_parameter", 2)])

    def test_unknown_symbol_and_version_warnings_stay_deduplicated(self):
        code = (
            'IDP.Miniapp.exitMiniapp();\nIDP.Miniapp.exitMiniapp();\n'
            'IDP.Miniapp.exit();\nIDP.Miniapp.exit();'
        )
        result = self.validator.validate(code, sdk_version="other")
        self.assertEqual([(issue["type"], issue["line"]) for issue in result["issues"]],
                         [("unknown_api", 1), ("sdk_version_mismatch", 3)])
        self.assertEqual(result["checked_symbols"], ["IDP.Miniapp.exitMiniapp", "IDP.Miniapp.exit"])


if __name__ == "__main__":
    unittest.main()
