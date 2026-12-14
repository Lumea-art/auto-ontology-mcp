"""Criterion 11 tests: end-to-end evaluation on held-out KO/EN dataset comparing Direct SQL vs Auto Ontology MCP."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_EVAL_PATH = Path(__file__).resolve().parent.parent / "benchmarks" / "eval_e2e.py"
_SPEC = importlib.util.spec_from_file_location("eval_e2e", _EVAL_PATH)
assert _SPEC and _SPEC.loader
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
run_e2e_evaluation = _MOD.run_e2e_evaluation


def test_e2e_evaluation_measures_all_required_metrics_and_separates_provenance():
    report = run_e2e_evaluation()
    assert report["user_data_transmitted"] is False
    assert "measured_local" in report
    assert "simulated_baseline" in report
    assert "not_measured" in report and len(report["not_measured"]) >= 1

    aom = report["measured_local"]["auto_ontology_mcp"]
    direct = report["simulated_baseline"]["direct_sql_naive"]

    for key in (
        "time_to_first_verified_answer_ms",
        "numeric_accuracy",
        "citation_match_rate",
        "unanswerable_hallucination_rate",
        "duplicate_ingest_count",
        "post_correction_residual_error_rate",
    ):
        assert key in aom
        assert key in direct

    assert aom["numeric_accuracy"] == 1.0
    assert aom["citation_match_rate"] == 1.0
    assert aom["unanswerable_hallucination_rate"] == 0.0
    assert aom["duplicate_ingest_count"] == 0
    assert aom["post_correction_residual_error_rate"] == 0.0

    # Verify Auto Ontology MCP outperforms naive Direct SQL baseline on accuracy, citations, hallucination, dedup, and post-correction.
    assert aom["numeric_accuracy"] > direct["numeric_accuracy"]
    assert aom["citation_match_rate"] > direct["citation_match_rate"]
    assert aom["unanswerable_hallucination_rate"] < direct["unanswerable_hallucination_rate"]
    assert aom["duplicate_ingest_count"] < direct["duplicate_ingest_count"]
    assert aom["post_correction_residual_error_rate"] < direct["post_correction_residual_error_rate"]

    # Confirm both Korean and English questions were evaluated.
    langs = {q["language"] for q in report["measured_local"]["questions"]}
    assert langs == {"ko", "en"}
