"""流程知识单元的可验收测试。

每个单元都必须满足：
1. 结构完整（出处、版本适用范围、正例、反例、期望）；
2. 单元里引用的每个实体都能被知识库真实解析（不允许写出不存在的 API）；
3. 正例工程通过 ProjectValidator，且没有 CRITICAL / HIGH；
4. 反例工程确实被指定的规则命中——「反例不报错」等于这条知识不可验收。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pytestmark = pytest.mark.skipif(
    not (ROOT / "data" / "knowledge" / "_index.json").is_file(),
    reason="需要已构建的知识库（data/knowledge）；先运行 scripts/run_pipeline.py。CI 中本测试在知识流水线后执行。",
)

from mcp_server.config import get_mcp_settings  # noqa: E402
from mcp_server.runtime import build_container  # noqa: E402
from mcp_server.services.knowledge import KnowledgeService  # noqa: E402

UNIT_DIR = ROOT / "knowledge_units" / "flow"
REQUIRED_UNITS = {"FLOW-UI-VM-001", "FLOW-EXPORT-002", "FLOW-HOST-003"}
SEVERITY_HARD = {"CRITICAL", "HIGH"}


def _units() -> list[dict]:
    files = sorted(UNIT_DIR.glob("*.json"))
    assert files, f"未找到流程知识单元：{UNIT_DIR}"
    return [json.loads(path.read_text(encoding="utf-8")) for path in files]


def _materialize(files: dict[str, str]) -> Path:
    root = Path(tempfile.mkdtemp(prefix="flow-unit-"))
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def container():
    return build_container(get_mcp_settings())


def test_units_cover_required_flows():
    ids = {unit["id"] for unit in _units()}
    missing = REQUIRED_UNITS - ids
    assert not missing, f"缺少必需流程单元：{missing}"


def test_units_have_required_fields():
    for unit in _units():
        for field in ("id", "title", "version_applicability", "sources", "claim",
                      "entities", "positive", "negative"):
            assert unit.get(field), f"{unit.get('id')} 缺少字段 {field}"
        assert unit["positive"].get("files"), f"{unit['id']} 正例缺少工程文件"
        assert unit["negative"].get("files"), f"{unit['id']} 反例缺少工程文件"
        assert unit["negative"]["expect"].get("codes_present"), \
            f"{unit['id']} 反例必须声明期望命中的规则码"


def test_unit_entities_are_resolvable(container):
    resolver = KnowledgeService(ROOT / "data" / "knowledge")
    unresolved: list[str] = []
    for unit in _units():
        for entity in unit["entities"]:
            if not resolver.resolve_deep(entity).found:
                unresolved.append(f"{unit['id']}:{entity}")
    assert not unresolved, f"单元引用了知识库无法解析的实体：{unresolved}"


@pytest.mark.parametrize("unit", _units(), ids=lambda u: u["id"])
def test_positive_example_passes_validation(unit, container):
    root = _materialize(unit["positive"]["files"])
    result = container.project_validator.validate_project(root)
    codes = {issue.code for issue in result.issues}
    hard = [issue for issue in result.issues if issue.severity in SEVERITY_HARD]
    assert not hard, (
        f"{unit['id']} 正例不应出现 CRITICAL/HIGH，实际："
        f"{[(issue.severity, issue.code, issue.message) for issue in hard]}"
    )
    absent = unit["positive"]["expect"].get("codes_absent") or []
    present_absent = [code for code in absent if code in codes]
    assert not present_absent, f"{unit['id']} 正例出现了不应出现的规则：{present_absent}"


@pytest.mark.parametrize("unit", _units(), ids=lambda u: u["id"])
def test_negative_example_is_caught(unit, container):
    root = _materialize(unit["negative"]["files"])
    result = container.project_validator.validate_project(root)
    codes = {issue.code for issue in result.issues}
    expected = set(unit["negative"]["expect"]["codes_present"])
    hit = expected & codes
    assert hit, (
        f"{unit['id']} 反例没有被期望规则命中；期望 {sorted(expected)}，"
        f"实际 {sorted(codes)}"
    )
