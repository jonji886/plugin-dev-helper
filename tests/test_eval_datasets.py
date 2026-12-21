import json

from eval.datasets import load_evaluation_dataset
from eval.scoring import score_answer


def test_shared_loader_merges_regression_cases_and_normalizes_sources(tmp_path):
    base = tmp_path / "gold.json"
    regression = tmp_path / "regression.json"
    base.write_text(json.dumps([{
        "id": "base-1", "question": "What exits?", "expected_answer": "exit",
        "expected_sources": ["IDP.Miniapp.exit"],
    }]), encoding="utf-8")
    regression.write_text(json.dumps([{
        "id": "feedback-1", "question": "Which API should I use?",
        "expected_answer": "Use IDP.Miniapp.exit", "reference_docs": ["IDP.Miniapp.exit"],
    }]), encoding="utf-8")

    cases = load_evaluation_dataset(base, regression)
    assert len(cases) == 2
    assert cases[0]["reference_docs"] == ["IDP.Miniapp.exit"]
    assert cases[0]["expected_sources"] == ["IDP.Miniapp.exit"]
    assert cases[1]["expected_sources"] == ["IDP.Miniapp.exit"]
    assert score_answer("Use IDP.Miniapp.exit to exit.", cases[1])[0] is True
