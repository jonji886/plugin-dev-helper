"""冻结评测集的完整性测试。

目的：冻结集一旦发布，任何改动都必须被发现。测试校验 manifest 的 SHA-256、
dev/holdout 不重叠、回归集非空且与冻结集一致——避免「悄悄改期望值让门禁变绿」。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CASES_DIR = ROOT / "eval" / "cases_v1"
MANIFEST = CASES_DIR / "manifest.json"


@pytest.fixture(scope="module")
def manifest() -> dict:
    assert MANIFEST.is_file(), "缺少冻结集 manifest，先运行 scripts/build_eval_cases.py"
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _load(name: str) -> list[dict]:
    return json.loads((CASES_DIR / name).read_text(encoding="utf-8"))


def test_manifest_hashes_match_files(manifest):
    for name, expected in manifest["sha256"].items():
        actual = hashlib.sha256((CASES_DIR / name).read_bytes()).hexdigest()
        assert actual == expected, f"{name} 与 manifest 记录的哈希不一致（冻结集被改动）"


def test_split_sizes_match_manifest(manifest):
    dev, holdout = _load("dev.json"), _load("holdout.json")
    assert len(dev) == manifest["dev"]
    assert len(holdout) == manifest["holdout"]
    assert len(dev) + len(holdout) == manifest["total"]
    assert 40 <= manifest["total"] <= 60


def test_splits_do_not_overlap():
    dev_ids = {case["id"] for case in _load("dev.json")}
    holdout_ids = {case["id"] for case in _load("holdout.json")}
    assert not dev_ids & holdout_ids


def test_categories_cover_required_slices(manifest):
    required = {"exact_symbol", "ambiguous_symbol", "multi_evidence",
                "version_conflict", "unanswerable", "zh_flow"}
    assert required <= set(manifest["by_category"])


def test_every_case_declares_expected_and_question():
    for name in ("dev.json", "holdout.json"):
        for case in _load(name):
            assert case.get("question"), f"{case.get('id')} 缺少 question"
            assert case.get("expected"), f"{case.get('id')} 缺少 expected"
            assert case.get("category")
            assert case.get("split") == name.split(".")[0]


def test_regression_cases_are_not_empty_and_come_from_frozen_set():
    path = ROOT / "eval" / "regression_cases.json"
    regression = json.loads(path.read_text(encoding="utf-8"))
    assert regression, "回归集为空：门禁没有被真正执行过（评审指出的原缺陷）"
    frozen_ids = {case["id"] for case in _load("dev.json")} | {
        case["id"] for case in _load("holdout.json")
    }
    for case in regression:
        assert case["expected_behavior"] == "abstain"
        assert case["id"].startswith("REG-")
        source = case["id"].removeprefix("REG-")
        assert source in frozen_ids, f"{case['id']} 不是来自冻结集"


def test_v2_holdout_is_disjoint_from_v1():
    """v2 必须与 v1 在「期望符号」上不重叠，否则不是新的留出样本。"""
    import hashlib

    v2_dir = ROOT / "eval" / "cases_v2"
    manifest_path = v2_dir / "manifest.json"
    assert manifest_path.is_file(), "缺少 v2 冻结集"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, expected in manifest["sha256"].items():
        actual = hashlib.sha256((v2_dir / name).read_bytes()).hexdigest()
        assert actual == expected, f"v2 {name} 与 manifest 哈希不一致"

    def ids_of(cases):
        return {i for case in cases for i in (case.get("expected", {}).get("ids") or [])}

    v1 = _load("dev.json") + _load("holdout.json")
    v2 = json.loads((v2_dir / "holdout.json").read_text(encoding="utf-8"))
    v1_exact = {c["expected"]["ids"][0] for c in v1 if c["category"] == "exact_symbol"}
    v2_exact = {c["expected"]["ids"][0] for c in v2 if c["category"] == "exact_symbol"}
    assert not (v1_exact & v2_exact), "v2 精确切片与 v1 重叠"

    v1_multi_primary = {c["expected"]["ids"][0] for c in v1 if c["category"] == "multi_evidence"}
    v2_multi_primary = {c["expected"]["ids"][0] for c in v2 if c["category"] == "multi_evidence"}
    assert not (v1_multi_primary & v2_multi_primary), "v2 多证据主条目与 v1 重叠"

    v1_amb = {c["api"]["args"]["symbol"] for c in v1 if c["category"] == "ambiguous_symbol"}
    v2_amb = {c["api"]["args"]["symbol"] for c in v2 if c["category"] == "ambiguous_symbol"}
    assert not (v1_amb & v2_amb), "v2 歧义组与 v1 重叠"

    v1_unans = {c["api"]["args"]["symbol"] for c in v1 if c["category"] == "unanswerable"}
    v2_unans = {c["api"]["args"]["symbol"] for c in v2 if c["category"] == "unanswerable"}
    assert not (v1_unans & v2_unans), "v2 不可回答符号与 v1 重叠"

    # v2 只用于评估：必须全是 holdout，不能有 dev 切片被调参
    assert all(case["split"] == "holdout" for case in v2)
    assert not (v2_dir / "dev.json").exists(), "v2 不应有 dev 切片"
