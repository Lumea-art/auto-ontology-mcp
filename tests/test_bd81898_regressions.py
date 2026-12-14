"""Automated regression tests locking the three risks reproduced on bd81898 (doc:056971).

1. Shared store lost update on rollback: A begins staging, B writes 900, A rolls back -> 900 must survive.
2. Unvalidated wrong join in retail demo: customers.customer_id = orders.order_id returns 240 rows in explore
   mode with a warning, is blocked in verify/report mode, and the corrected join returns 3,200 rows.
3. Value drift passing row-count golden query: SUM(amount) changing from 100 to 1,000 must fail golden query
   value/tolerance assertions, and report mode must allow zero new disputed facts.
"""

from __future__ import annotations

from pathlib import Path

from auto_ontology_mcp.demo import build_demo_database
from auto_ontology_mcp.service import OntologyService


def test_bd81898_case1_shared_store_rollback_preserves_other_writer(settings):
    """A begins staging, B commits row 900, A rolls back -> both 100 and 900 must remain."""
    svc_a = OntologyService(settings)
    svc_b = OntologyService(settings)

    svc_a.knowledge.define_entity(
        "Ledger",
        [{"name": "entry_key", "type": "text"}, {"name": "amount", "type": "integer"}],
        table="ledger",
        keys=["entry_key"],
    )
    svc_a.knowledge.add_records("Ledger", [{"entry_key": "initial", "amount": 100}], source={"title": "seed"})

    svc_a.staging.begin("batch-a", owner="agent-a")
    svc_a.knowledge.add_records("Ledger", [{"entry_key": "staged_a", "amount": 555}], source={"title": "batch-a"})
    svc_b.knowledge.add_records("Ledger", [{"entry_key": "committed_b", "amount": 900}], source={"title": "batch-b"})

    rb = svc_a.staging.rollback("abort batch-a", owner="agent-a")
    assert rb["rolled_back"] is True

    rows = svc_a.run_sql("SELECT entry_key, amount FROM ledger ORDER BY entry_key", datasource="knowledge")["rows"]
    by_key = {r[0]: r[1] for r in rows}
    assert by_key["initial"] == 100
    assert by_key["committed_b"] == 900, f"B's committed row was lost on A's rollback: {by_key}"
    assert "staged_a" not in by_key, f"A's staged row should have been rolled back: {by_key}"


def test_bd81898_case2_wrong_join_240_blocked_strict_and_3200_allowed(settings, tmp_path: Path):
    """Retail demo: wrong join returns 240 in explore, is blocked in verify/report, fixed join returns 3,200."""
    db_path = tmp_path / "demo_retail.sqlite"
    build_demo_database(db_path)
    svc = OntologyService(settings)
    svc.add_datasource("demo", f"sqlite:///{db_path}", scan=True)

    wrong_sql = (
        "SELECT COUNT(*) AS cnt FROM customers c "
        "JOIN orders o ON c.customer_id = o.order_id"
    )
    correct_sql = (
        "SELECT COUNT(*) AS cnt FROM customers c "
        "JOIN orders o ON o.customer_id = c.customer_id"
    )

    explore_res = svc.run_sql(wrong_sql, datasource="demo", policy="explore")
    assert explore_res["rows"] == [[240]]
    assert any("customer_id" in w or "not a relationship" in w for w in explore_res["warnings"])

    verify_res = svc.run_sql(wrong_sql, datasource="demo", policy="verify")
    assert verify_res["blocked"] is True
    assert verify_res["rows"] == []
    assert verify_res["errors"]

    report_res = svc.run_sql(wrong_sql, datasource="demo", policy="report")
    assert report_res["blocked"] is True
    assert report_res["rows"] == []

    good_res = svc.run_sql(correct_sql, datasource="demo", policy="report")
    assert good_res.get("blocked") is not True
    assert good_res["rows"] == [[3200]]


def test_bd81898_case3_golden_query_catches_sum_100_to_1000_and_report_disallows_disputes(settings):
    """SUM changing from 100 to 1,000 must fail golden query assertions; report mode disallows new disputes."""
    svc = OntologyService(settings)
    svc.knowledge.define_entity(
        "SalesLedger",
        [{"name": "entry_key", "type": "text"}, {"name": "amount", "type": "integer"}],
        table="sales_ledger",
        keys=["entry_key"],
    )
    svc.knowledge.add_records("SalesLedger", [{"entry_key": "e1", "amount": 100}], source={"title": "ledger"})

    svc.staging.save_golden_query(
        "total_amount",
        "SELECT SUM(amount) AS total FROM sales_ledger",
        expect_rows=1,
        datasource="knowledge",
        expected_values={"total": 100},
        tolerance=0.0,
    )

    svc.staging.begin("mutate-amount")
    svc.knowledge.add_records("SalesLedger", [{"entry_key": "e1", "amount": 1000}], source={"title": "ledger"}, on_conflict="update")
    report = svc.staging.verify()
    assert report["passed"] is False
    assert any("100" in p and "1000" in p for p in report["problems"]), report["problems"]
    svc.staging.rollback()

    # In report policy, even 1 new disputed fact must fail verify (max_disputed_increase=0).
    svc.staging.begin("new-dispute")
    svc.knowledge.add_records(
        "SalesLedger",
        [{"entry_key": "e1", "amount": 999}],
        source={"title": "unverified_rumor"},
        on_conflict="flag",
    )
    strict_report = svc.staging.verify(policy="report")
    assert strict_report["passed"] is False
    assert strict_report["disputed"]["allowed_rise"] == 0
    assert strict_report["disputed"]["rise"] >= 1
    svc.staging.rollback()
