"""SQL that runs and answers wrongly: the benchmark's runner, its baseline, and the checks' edges."""

from __future__ import annotations

import importlib.util
import json
import logging
import re
import sys
from pathlib import Path

import pytest
import sqlglot

from auto_ontology_mcp import pitfalls

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("sql_pitfalls", ROOT / "benchmarks" / "sql_pitfalls.py")
bench = importlib.util.module_from_spec(_spec)
sys.modules["sql_pitfalls"] = bench
_spec.loader.exec_module(bench)
SETS = json.loads(bench.ITEMS_PATH.read_text(encoding="utf-8"))["sets"]


@pytest.mark.parametrize(("name", "least"), [("dev", 1.0), ("holdout", 0.9)])
def test_the_baseline_holds_without_a_false_alarm(name, least):
    report = bench.run_set(name, SETS[name])
    assert report.broken == [] and report.false_alarms == []
    assert report.recall >= least, report.missed


def test_the_sets_are_as_large_as_promised():
    assert len(SETS["dev"]["pairs"]) == 33 and len(SETS["holdout"]["pairs"]) >= 20
    assert sum(len(s["clean"]) for s in SETS.values()) >= 40
    assert SETS["dev"]["database"] != SETS["holdout"]["database"]


def test_the_runner_fails_on_equal_results_low_recall_and_false_alarms(tmp_path, capsys):
    same = "SELECT COUNT(*) FROM orders"
    pair = {"id": "equal", "kind": "x", "question": "How many orders?", "wrong": same, "right": same}
    missed = {**pair, "id": "missed", "wrong": "SELECT COUNT(*) FROM customers"}
    flagged = {"id": "flagged", "question": "How many orders?", "sql": "SELECT COUNT(*) FROM orders WHERE status = NULL"}

    def run(pairs, clean, *options):
        path = tmp_path / "items.json"
        path.write_text(json.dumps({"sets": {"dev": {"database": "demo", "pairs": pairs, "clean": clean}}}), encoding="utf-8")
        return bench.main(["--set", "dev", "--items", str(path), *options]), capsys.readouterr()

    code, out = run([pair], [])
    assert code == 1 and "same result" in out.out
    assert run([missed], [])[0] == 0  # thresholds are opt-in
    code, out = run([missed], [], "--min-recall", "0.5")
    assert code == 1 and "missed: missed" in out.out and "recall" in out.err
    code, out = run([], [flagged], "--max-false-positives", "0")
    assert code == 1 and "false alarm" in out.err
    assert run([], [flagged], "--max-mean-ms", "0.0001")[0] == 1


def test_a_wrong_query_gets_one_message_per_mistake_with_a_fix(svc):
    result = svc.validate_sql("SELECT COUNT(*) FROM orders WHERE status = NULL")
    found = result["errors"] + result["warnings"]
    assert len(found) == 1 and "IS NULL" in found[0]


def _check(sql, dialect, question=""):
    tree = sqlglot.parse_one(sql, read=dialect)
    return pitfalls.check(pitfalls.Query(tree, dialect, lambda *_: None, question))


@pytest.mark.parametrize("dialect", ["postgres", "mysql", "duckdb", "oracle", "tsql", "snowflake", "bigquery"])
def test_checks_run_on_every_dialect_without_a_profile(dialect, caplog):
    with caplog.at_level(logging.WARNING):
        errors, _ = _check("SELECT a FROM t WHERE a = NULL", dialect)
        assert errors
        assert _check("SELECT a, SUM(b) FROM t WHERE a = 1 OR a = 2 GROUP BY a", dialect) == ([], [])
    assert "failed" not in caplog.text


def test_logs_name_the_kind_and_not_the_literal(svc, caplog):
    with caplog.at_level(logging.INFO, logger="auto_ontology_mcp"):
        svc.validate_sql("SELECT COUNT(*) FROM orders WHERE status = 'Top-Secret' AND status = 'Other'")
    assert re.search(r"sql pitfalls found: .*contradiction", caplog.text)
    assert "Top-Secret" not in caplog.text


def test_ci_runs_the_benchmark_with_thresholds():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert re.search(r"sql_pitfalls.py --set dev .*--min-recall", ci) and re.search(r"sql_pitfalls.py --set holdout .*--min-recall", ci)
