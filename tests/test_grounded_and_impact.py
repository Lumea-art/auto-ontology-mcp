"""Criteria 8 & 9 tests: bilingual grounded answers (KO/EN) and change detection, deduplication, impact analysis, selective revalidation."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from auto_ontology_mcp.demo import build_demo_database
from auto_ontology_mcp.demo_knowledge import seed_demo_knowledge
from auto_ontology_mcp.grounded import build_grounded_answer, seed_promotion_knowledge
from auto_ontology_mcp.impact import (
    ingest_document_revision,
    list_change_events,
    register_report,
    revalidate_impacted,
    scan_and_detect_schema_changes,
    update_metric_and_track_impact,
)
from auto_ontology_mcp.service import OntologyService


# ----------------------------------------------------------------- Criterion 8: Bilingual Grounded Answers


def _setup_retail_and_promo(settings, tmp_path: Path) -> OntologyService:
    db_path = tmp_path / "demo_retail.sqlite"
    build_demo_database(db_path)
    svc = OntologyService(settings)
    svc.add_datasource("demo", f"sqlite:///{db_path}", scan=True)
    svc.save_table_terms(
        "order_lines",
        [
            {
                "name": "Order Line",
                "description": "Line item of a retail order.",
                "columns": [
                    {"column": "order_line_id", "display_name": "Order Line ID"},
                    {"column": "order_id", "display_name": "Order ID"},
                    {"column": "product_id", "display_name": "Product ID"},
                    {"column": "quantity", "display_name": "Quantity"},
                    {"column": "unit_price", "display_name": "Unit Price"},
                    {"column": "discount_pct", "display_name": "Discount Pct"},
                    {"column": "line_total", "display_name": "Revenue"},
                ],
            }
        ],
        datasource="demo",
    )
    seed_demo_knowledge(svc)
    seed_promotion_knowledge(svc)
    return svc


def test_grounded_answer_korean_and_english_revenue_and_promotion(settings, tmp_path: Path):
    svc = _setup_retail_and_promo(settings, tmp_path)

    ko = build_grounded_answer(
        svc,
        "2024년 매출과 프로모션 조건을 배송지 기준으로 알려줘",
        datasource="demo",
        policy="report",
    )
    assert ko["language"] == "ko"
    assert ko["blocked"] is False
    assert ko["period"] == "2024"
    assert ko["calculation_basis"]["basis"] == "delivery"
    assert ko["calculation_basis"]["join_column"] == "customers.delivery_city_id"
    assert ko["metrics"]["rows"] and ko["metrics"]["rows"][0][0] > 0
    assert "order_lines" in ko["sql"]
    assert len(ko["joins"]) >= 3
    assert any(t["term"] == "Order Line" for t in ko["term_approvals"])
    assert len(ko["document_citations"]) >= 1
    assert any(c.get("locator") or c.get("heading") for c in ko["document_citations"])
    assert len(ko["unresolved_disputes"]) >= 1
    assert len(ko["follow_up_checks"]) >= 1

    en = build_grounded_answer(
        svc,
        "What was 2024 revenue and which promotion rules applied by billing state?",
        datasource="demo",
        policy="report",
    )
    assert en["language"] == "en"
    assert en["blocked"] is False
    assert en["period"] == "2024"
    assert en["calculation_basis"]["basis"] == "billing"
    assert en["calculation_basis"]["join_column"] == "customers.billing_city_id"
    assert en["metrics"]["rows"] and en["metrics"]["rows"][0][0] > 0
    assert len(en["document_citations"]) >= 1
    assert len(en["unresolved_disputes"]) >= 1
    assert len(en["follow_up_checks"]) >= 1


# ----------------------------------------------------------------- Criterion 9: Change Detection & Selective Revalidation


def build_sales_service(settings, tmp_path: Path) -> OntologyService:
    """Sales db with an orders and a regions golden query and report each (shared with test_mcp_trilogy_tools)."""
    db = tmp_path / "sales.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, amount REAL, status TEXT)")
    con.execute("CREATE TABLE regions (region_id INTEGER PRIMARY KEY, name TEXT)")
    con.execute("INSERT INTO orders VALUES (1, 100.0, 'completed'), (2, 200.0, 'completed')")
    con.execute("INSERT INTO regions VALUES (1, 'Midwest')")
    con.commit()
    con.close()

    svc = OntologyService(settings)
    svc.add_datasource("sales", f"sqlite:///{db}", scan=True)
    svc.save_table_terms(
        "orders",
        [
            {
                "name": "Order",
                "description": "Sales order.",
                "columns": [
                    {"column": "order_id", "display_name": "Order ID"},
                    {"column": "amount", "display_name": "Amount"},
                    {"column": "status", "display_name": "Status"},
                ],
            }
        ],
        datasource="sales",
    )

    # Register two golden queries & two reports: one on orders, one unrelated on regions.
    svc.staging.save_golden_query("orders_total", "SELECT SUM(amount) AS total FROM orders", expect_rows=1, datasource="sales")
    svc.staging.save_golden_query("regions_count", "SELECT COUNT(*) AS cnt FROM regions", expect_rows=1, datasource="sales")
    svc.save_example_query("Total order amount", "SELECT SUM(amount) FROM orders", datasource="sales")
    register_report(svc, "Monthly Orders Report", "SELECT SUM(amount) AS total FROM orders", datasource="sales", terms=["Order", "NetRevenue"])
    register_report(svc, "Region Directory Report", "SELECT name FROM regions", datasource="sales", terms=["Region"])
    return svc


def test_document_deduplication_revision_impact_and_selective_revalidation(settings, tmp_path: Path):
    svc = build_sales_service(settings, tmp_path)
    db = tmp_path / "sales.sqlite"

    # 1. Document ingestion + exact re-ingestion deduplication (0 duplicates).
    src_v1 = {"title": "Promo Guide", "uri": "doc://promo-guide", "original_text": "# Promo\n10% off."}
    p_v1 = [{"heading": "Discount", "text": "10% off eligible orders.", "terms": ["Order"]}]
    first = ingest_document_revision(svc, src_v1, p_v1)
    assert first["status"] == "created"
    second = ingest_document_revision(svc, src_v1, p_v1)
    assert second["status"] == "unchanged"
    assert second["deduplicated"] is True
    assert second["duplicate_count"] == 0

    # 2. Modified document revision replaces passages cleanly, records change_event, finds impacted facts/reports.
    src_v2 = {"title": "Promo Guide", "uri": "doc://promo-guide", "original_text": "# Promo\n15% off."}
    p_v2 = [{"heading": "Discount", "text": "15% off eligible orders.", "terms": ["Order"]}]
    rev = ingest_document_revision(svc, src_v2, p_v2)
    assert rev["status"] == "updated"
    assert rev["change_event_id"] is not None
    assert rev["impact"]["totals"]["facts"] >= 1
    assert any(r["name"] == "Monthly Orders Report" for r in rev["impact"]["reports"])
    assert not any(r["name"] == "Region Directory Report" for r in rev["impact"]["reports"])

    # Verify zero duplicate passages exist in knowledge.sqlite for this source.
    p_rows = svc.run_sql(f"SELECT text FROM passages WHERE source_id = {rev['source_id']}", datasource="knowledge")["rows"]
    assert len(p_rows) == 1
    assert p_rows[0][0] == "15% off eligible orders."

    # 3. DB schema change detection (add column to orders) + selective revalidation.
    con = sqlite3.connect(db)
    con.execute("ALTER TABLE orders ADD COLUMN promo_code TEXT")
    con.commit()
    con.close()
    schema_chg = scan_and_detect_schema_changes(svc, "sales")
    assert schema_chg["changed"] is True
    assert "orders.promo_code" in schema_chg["diff"]["added_columns"]
    assert any(g["name"] == "orders_total" for g in schema_chg["impact"]["golden_queries"])
    assert not any(g["name"] == "regions_count" for g in schema_chg["impact"]["golden_queries"])

    reval = revalidate_impacted(svc, schema_chg["impact"])
    assert reval["all_passed"] is True
    assert [g["name"] for g in reval["golden_queries"]] == ["orders_total"]
    assert [r["name"] for r in reval["reports"]] == ["Monthly Orders Report"]
    assert reval["skipped_unrelated"]["golden_queries"] == 1
    assert reval["skipped_unrelated"]["reports"] == 1

    # 4. Metric definition change detection.
    m_chg = update_metric_and_track_impact(
        svc, "Order", "NetRevenue", "SUM(amount)", kind="measure", datasource="sales"
    )
    assert m_chg["changed"] is True
    assert m_chg["change_event_id"] is not None
    assert any(r["name"] == "Monthly Orders Report" for r in m_chg["impact"]["reports"])

    # Change history contains document_revision, schema_change, and metric_change events.
    kinds = {e["kind"] for e in list_change_events(svc)}
    assert {"document_revision", "schema_change", "metric_change"} <= kinds
