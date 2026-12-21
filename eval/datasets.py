"""Shared loader for the golden dataset and manually curated regression cases."""

from __future__ import annotations

import json
from pathlib import Path


def load_evaluation_dataset(base_path: Path, regression_path: Path | None = None) -> list[dict]:
    """Load both eval entrypoints' datasets and normalize source-field aliases."""
    base_path = Path(base_path)
    cases = json.loads(base_path.read_text(encoding="utf-8"))
    if not isinstance(cases, list):
        raise ValueError(f"{base_path} must contain a JSON array")

    if regression_path is not None and Path(regression_path).exists():
        path = Path(regression_path)
        regression_cases = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(regression_cases, list):
            raise ValueError(f"{path} must contain a JSON array")
        cases.extend(regression_cases)

    normalized: list[dict] = []
    seen_ids: set[str] = set()
    for raw_case in cases:
        if not isinstance(raw_case, dict):
            raise ValueError("Each evaluation case must be a JSON object")
        case = dict(raw_case)
        reference_docs = case.get("reference_docs")
        expected_sources = case.get("expected_sources")
        if not isinstance(reference_docs, list) and isinstance(expected_sources, list):
            case["reference_docs"] = list(expected_sources)
        if not isinstance(expected_sources, list) and isinstance(reference_docs, list):
            case["expected_sources"] = list(reference_docs)
        case_id = str(case.get("id", ""))
        if case_id and case_id in seen_ids:
            continue
        if case_id:
            seen_ids.add(case_id)
        normalized.append(case)
    return normalized