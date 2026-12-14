"""DuckDB integration: an embedded file, so the suite runs it without a server."""

from __future__ import annotations

from pathlib import Path
import shutil
import sqlite3

import pytest

duckdb = pytest.importorskip("duckdb")
pytest.importorskip("duckdb_engine")

from auto_ontology_mcp.demo import build_demo_database  # noqa: E402
from auto_ontology_mcp.service import OntologyService  # noqa: E402

from conftest import DEMO_TERMS  # noqa: E402

ORDER = [
    "regions", "states", "cities", "employees", "customers", "product_categories", "products",
    "tags", "product_tags", "orders", "order_lines",
]


@pytest.fixture(scope="module")
def duck_file(tmp_path_factory) -> Path:
    """The demo as a DuckDB file, built once for the module and copied per test."""
    path = tmp_path_factory.mktemp("duckdb") / "demo.duckdb"
    sqlite_path = build_demo_database(path.with_suffix(".sqlite"))
    src = sqlite3.connect(sqlite_path)
    con = duckdb.connect(str(path))
    con.execute("BEGIN")  # DuckDB's executemany is slow outside one transaction
    for name, ddl in src.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'").fetchall():
        con.execute(ddl)
        rows = src.execute(f"SELECT * FROM {name}").fetchall()
        if rows:
            marks = ",".join(["?"] * len(rows[0]))
            con.executemany(f"INSERT INTO {name} VALUES ({marks})", rows)
    con.execute("CREATE VIEW v_orders AS SELECT order_id, status, customer_id FROM orders")
    con.execute("COMMIT")
    con.close()
    src.close()
    return path


@pytest.fixture()
def duck_svc(settings, duck_file) -> OntologyService:
    path = settings.home / "demo.duckdb"
    shutil.copy(duck_file, path)
    svc = OntologyService(settings)
    svc.add_datasource("shop", f"duckdb:///{path}")
    return svc


def _tables(svc: OntologyService) -> dict[str, dict]:
    return {t["name"]: t for t in svc.store.tables(svc.ds()["id"])}


def test_duckdb_scan_reads_columns_and_keys(duck_svc):
    tables = _tables(duck_svc)
    assert set(tables) >= set(ORDER)

    cities = {c["name"] for c in duck_svc.store.columns(tables["cities"]["id"])}
    assert cities == {"city_id", "city_name", "state_id", "population"}
    assert tables["product_tags"]["pk"] == ["product_id", "tag_id"]

    rels = {(r["source"], r["target"]): r for r in duck_svc.list_relationships(status="all")["relationships"]}
    assert rels[("orders.customer_id", "customers.customer_id")]["status"] == "accepted"
    assert rels[("states.region_id", "regions.region_id")]["origin"] == "declared"


def test_duckdb_scan_profiles_and_indexes_values(duck_svc):
    columns = duck_svc.store.columns_for_datasource(duck_svc.ds()["id"])
    assert any(c.get("value_index_complete") for c in columns)
    status = next(c for c in columns if c["name"] == "status")
    assert status["value_set_complete"] == 1
    assert "Delivered" in (status.get("sample_values") or [])


def test_duckdb_models_and_answers(duck_svc):
    for table, terms in DEMO_TERMS.items():
        duck_svc.save_table_terms(table, terms)

    hops = duck_svc.get_query_context(["Order Line", "State"])["join_path"]["hops"]
    assert [h["to"] for h in hops][-1] == "states"

    result = duck_svc.check_answerable(
        "Sales of Cycling Gloves in Colorado and Seattle", ["Cycling Gloves", "Colorado", "Seattle"]
    )
    assert {e["entity"]: e["state"] for e in result["entities"]} == {
        "Cycling Gloves": "covered_by_value", "Colorado": "covered_by_value", "Seattle": "covered_by_value",
    }
    assert duck_svc.lookup_values("customers.customer_name", contains="a", limit=3)["matches"]

    sql = (
        "SELECT s.state_name, SUM(l.line_total) AS revenue FROM order_lines l "
        "JOIN orders o ON o.order_id = l.order_id JOIN customers c ON c.customer_id = o.customer_id "
        "JOIN cities ci ON ci.city_id = c.delivery_city_id JOIN states s ON s.state_id = ci.state_id "
        "WHERE o.status = 'Delivered' GROUP BY 1 LIMIT 3"
    )
    assert duck_svc.run_sql(sql)["row_count"] > 0
    warnings = " ".join(duck_svc.validate_sql(sql.replace("'Delivered'", "'delivered'"))["warnings"])
    assert "Delivered" in warnings


def test_duckdb_reads_view_definitions(duck_svc):
    tables = _tables(duck_svc)
    view = tables["v_orders"]
    assert view["table_type"] == "view"
    assert ["", "orders"] in (view.get("view_sources") or [])

def test_a_same_named_table_in_another_schema_is_not_mixed_in(settings, tmp_path):
    """The catalog queries read the current schema only, not every table with that name."""
    path = tmp_path / "two_schemas.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, status TEXT)")
    con.execute("INSERT INTO orders VALUES (1, 'Delivered')")
    con.execute("CREATE SCHEMA staging")
    con.execute("CREATE TABLE staging.orders (order_id INTEGER, staging_only TEXT)")
    con.execute("INSERT INTO staging.orders VALUES (1, 'x')")
    con.close()

    svc = OntologyService(settings)
    svc.add_datasource("shop", f"duckdb:///{path}")

    table = next(t for t in svc.store.tables(svc.ds()["id"]) if t["name"] == "orders")
    assert [c["name"] for c in svc.store.columns(table["id"])] == ["order_id", "status"]
    assert table["pk"] == ["order_id"]
