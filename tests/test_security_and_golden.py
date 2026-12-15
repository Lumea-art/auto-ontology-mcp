"""Criteria 4 & 5 tests: extended golden queries, RBAC access control, PII result protection, OS credential store migration."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from auto_ontology_mcp.errors import OntologyError
from auto_ontology_mcp.security import (
    AccessPolicy,
    CredentialStore,
    has_plaintext_secret,
    is_cred_ref,
    migrate_plaintext_urls,
    resolve_url,
)
from auto_ontology_mcp.service import OntologyService


# ----------------------------------------------------------------- Criterion 4: Extended Golden Queries


def test_golden_query_tolerance_duplicate_rate_and_ledger_reconciliation(settings):
    svc = OntologyService(settings)
    svc.knowledge.define_entity(
        "OrderLine",
        [{"name": "order_ref", "type": "text"}, {"name": "amount", "type": "number"}],
        table="order_lines_k",
    )
    svc.knowledge.define_entity(
        "LedgerSummary",
        [{"name": "bucket", "type": "text"}, {"name": "total", "type": "number"}],
        table="ledger_summary_k",
        keys=["bucket"],
    )
    svc.knowledge.add_records(
        "OrderLine",
        [{"order_ref": "O1", "amount": 40.0}, {"order_ref": "O2", "amount": 60.0}],
        source={"title": "orders"},
    )
    svc.knowledge.add_records(
        "LedgerSummary",
        [{"bucket": "all", "total": 100.0}],
        source={"title": "summary"},
    )

    # 1. Expected value with tolerance + ledger reconciliation
    svc.staging.save_golden_query(
        "summary_reconciles_ledger",
        "SELECT total FROM ledger_summary_k WHERE bucket = 'all'",
        expect_rows=1,
        datasource="knowledge",
        expected_values={"total": 100.0},
        tolerance=0.5,
        ledger_sql="SELECT SUM(amount) AS total FROM order_lines_k",
        reconcile_column="total",
        reconcile_tolerance=0.01,
    )
    # 2. Duplicate rate assertion
    svc.staging.save_golden_query(
        "no_dup_orders",
        "SELECT order_ref, amount FROM order_lines_k",
        min_rows=1,
        datasource="knowledge",
        max_duplicate_rate=0.0,
        duplicate_key_columns=["order_ref"],
    )

    assert all(g["passed"] for g in svc.staging.run_golden())

    # Within tolerance (100.2) still fails ledger reconciliation against 100.0 (tol 0.01).
    svc.staging.begin("drift-test")
    svc.knowledge.add_records("LedgerSummary", [{"bucket": "all", "total": 100.2}], on_conflict="update")
    rep = svc.staging.verify()
    assert rep["passed"] is False
    assert any("ledger mismatch" in p for p in rep["problems"]), rep["problems"]
    svc.staging.rollback()

    # Introducing duplicate order_ref violates max_duplicate_rate=0.0.
    svc.staging.begin("dup-test")
    svc.knowledge.add_records("OrderLine", [{"order_ref": "O1", "amount": 45.0}])
    rep_dup = svc.staging.verify()
    assert rep_dup["passed"] is False
    assert any("duplicate rate" in p for p in rep_dup["problems"]), rep_dup["problems"]
    svc.staging.rollback()


# ----------------------------------------------------------------- Criterion 5: RBAC, PII, Credential Store


def test_rbac_per_user_datasource_and_tool_access(settings, tmp_path: Path):
    db_a = tmp_path / "sales.sqlite"
    db_b = tmp_path / "hr.sqlite"
    for p in (db_a, db_b):
        con = sqlite3.connect(p)
        con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        con.execute("INSERT INTO items VALUES (1, 'ok')")
        con.commit()
        con.close()

    policy_file = tmp_path / "policy.json"
    policy_file.write_text(
        json.dumps(
            {
                "default_deny": True,
                "users": {
                    "alice": {"role": "viewer", "datasources": ["sales"], "token": "tok-alice"},
                    "bob": {"role": "admin", "datasources": ["*"], "token": "tok-bob"},
                },
            }
        ),
        encoding="utf-8",
    )

    svc = OntologyService(replace(settings, access_policy_path=policy_file, user="bob"))
    svc.add_datasource("sales", f"sqlite:///{db_a}", scan=True)
    svc.add_datasource("hr", f"sqlite:///{db_b}", scan=True)

    # Alice can query sales, but is blocked from hr.
    ok = svc.run_sql("SELECT id, name FROM items", datasource="sales", principal="alice")
    assert ok["rows"] == [[1, "ok"]]

    with pytest.raises(OntologyError, match="not permitted to access datasource 'hr'"):
        svc.run_sql("SELECT id, name FROM items", datasource="hr", principal="alice")

    # Alice (viewer) cannot use write tools like save_example_query.
    policy = AccessPolicy.from_file(policy_file)
    with pytest.raises(OntologyError, match="not permitted to use tool 'save_example_query'"):
        policy.authorize("alice", datasource="sales", tool="save_example_query")
    assert policy.authenticate_token("tok-alice").username == "alice"
    assert policy.authenticate_token("wrong-token") is None


def test_pii_result_masking_redaction_and_blocking(settings, tmp_path: Path):
    db = tmp_path / "people.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT, phone TEXT, tier TEXT)")
    con.execute("INSERT INTO customers VALUES (1, 'alice@secret.test', '555-0199', 'gold')")
    con.commit()
    con.close()

    svc_mask = OntologyService(replace(settings, pii_result_mode="mask"))
    svc_mask.add_datasource("crm", f"sqlite:///{db}", scan=True)
    res_mask = svc_mask.run_sql("SELECT id, email, phone, tier FROM customers", datasource="crm")
    assert res_mask["rows"] == [[1, "***", "***", "gold"]]
    assert set(res_mask["pii_masked_columns"]) == {"email", "phone"}

    svc_redact = OntologyService(replace(settings, pii_result_mode="redact"))
    res_redact = svc_redact.run_sql("SELECT id, email, tier FROM customers", datasource="crm")
    assert res_redact["rows"] == [[1, "[REDACTED]", "gold"]]

    svc_block = OntologyService(replace(settings, pii_result_mode="block"))
    with pytest.raises(OntologyError, match="blocked by PII result policy"):
        svc_block.run_sql("SELECT id, email FROM customers", datasource="crm")


def test_credential_store_and_safe_plaintext_url_migration(settings, tmp_path: Path):
    db = tmp_path / "app.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    con.execute("INSERT INTO t VALUES (1, 'hello')")
    con.commit()
    con.close()

    svc = OntologyService(replace(settings, credential_backend="file"))
    # Insert a datasource with a plaintext password in URL directly (simulating legacy store).
    svc.add_datasource("local_app", f"sqlite:///{db}", scan=True)
    legacy_url = "postgresql+psycopg://analyst:SuperSecretPass123@db.internal:5432/analytics"
    assert has_plaintext_secret(legacy_url) is True
    with svc.store.tx() as con_s:
        con_s.execute(
            "INSERT INTO datasource (id, name, url, dialect, created_at) VALUES (?, ?, ?, ?, ?)",
            ("ds_legacy", "warehouse", legacy_url, "postgresql", "2026-01-01T00:00:00+00:00"),
        )

    cred_store = CredentialStore(backend="file", file_path=tmp_path / "creds.json")
    dry = migrate_plaintext_urls(svc, cred_store, dry_run=True)
    assert len(dry["candidates"]) == 1
    assert dry["candidates"][0]["name"] == "warehouse"
    assert "SuperSecretPass123" not in dry["candidates"][0]["masked_url"]

    migrated = migrate_plaintext_urls(svc, cred_store, verify_connection=True)
    assert len(migrated["migrated"]) == 1
    assert migrated["migrated"][0]["ref"] == "cred://warehouse"

    # Plaintext password is gone from ontology.db and resolves transparently via CredentialStore.
    ds_row = svc.store.datasource_by_name("warehouse")
    assert is_cred_ref(ds_row["url"])
    assert "SuperSecretPass123" not in ds_row["url"]
    assert resolve_url(ds_row["url"], cred_store) == legacy_url

    # End-to-end query via cred:// reference on SQLite datasource.
    svc.credentials.set("local_app", f"sqlite:///{db}")
    with svc.store.tx() as con_s:
        con_s.execute("UPDATE datasource SET url = ? WHERE name = ?", ("cred://local_app", "local_app"))
    svc.connections.forget(svc.store.datasource_by_name("local_app")["id"])
    res = svc.run_sql("SELECT id, v FROM t", datasource="local_app")
    assert res["rows"] == [[1, "hello"]]


@pytest.mark.asyncio
async def test_rbac_enforced_across_all_service_and_mcp_tools(settings, tmp_path: Path):
    from fastmcp import Client
    from fastmcp.exceptions import ToolError

    from auto_ontology_mcp.server import build_server

    db_a = tmp_path / "sales.sqlite"
    db_b = tmp_path / "hr.sqlite"
    db_c = tmp_path / "rogue.sqlite"
    for p in (db_a, db_b, db_c):
        con = sqlite3.connect(p)
        con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        con.execute("INSERT INTO items VALUES (1, 'ok')")
        con.commit()
        con.close()

    policy_file = tmp_path / "policy.json"
    policy_file.write_text(
        json.dumps(
            {
                "default_deny": True,
                "users": {
                    "alice": {"role": "viewer", "datasources": ["sales"], "token": "tok-alice"},
                    "bob": {"role": "admin", "datasources": ["*"], "token": "tok-bob"},
                },
            }
        ),
        encoding="utf-8",
    )

    admin_svc = OntologyService(replace(settings, access_policy_path=policy_file, user="bob"))
    admin_svc.add_datasource("sales", f"sqlite:///{db_a}", scan=True)
    admin_svc.add_datasource("hr", f"sqlite:///{db_b}", scan=True)

    viewer_settings = replace(settings, access_policy_path=policy_file, user="alice")
    viewer_svc = OntologyService(viewer_settings)

    # Direct service calls: viewer cannot add_datasource or describe forbidden datasource.
    with pytest.raises(OntologyError, match="not permitted to use tool 'add_datasource'"):
        viewer_svc.add_datasource("rogue", f"sqlite:///{db_c}", scan=True)
    assert viewer_svc.store.datasource_by_name("rogue") is None

    with pytest.raises(OntologyError, match="not permitted to access datasource 'hr'"):
        viewer_svc.describe_table("items", datasource="hr")

    assert viewer_svc.describe_table("items", datasource="sales")["table"] == "items"

    # MCP server calls: viewer is blocked from write tools (including knowledge tools) and forbidden datasources.
    mcp = build_server(viewer_settings, viewer_svc)
    async with Client(mcp) as client:
        with pytest.raises(ToolError, match="not permitted to use tool 'add_datasource'"):
            await client.call_tool("add_datasource", {"name": "rogue", "url": f"sqlite:///{db_c}"})
        with pytest.raises(ToolError, match="not permitted to use tool 'define_entity'"):
            await client.call_tool(
                "define_entity",
                {"name": "Note", "columns": [{"name": "title", "type": "text"}]},
            )
        with pytest.raises(ToolError, match="not permitted to access datasource 'hr'"):
            await client.call_tool("describe_table", {"table": "items", "datasource": "hr"})
        ok = await client.call_tool("run_sql", {"sql": "SELECT id, name FROM items", "datasource": "sales"})
        assert ok.data["rows"] == [[1, "ok"]]


@pytest.mark.parametrize(
    "query",
    [
        "WITH c AS (SELECT email AS contact FROM customers) SELECT contact FROM c",
        "SELECT t.contact FROM (SELECT email AS contact FROM customers) t",
        "WITH a AS (SELECT email AS x FROM customers), b AS (SELECT UPPER(x) AS y FROM a) SELECT y FROM b",
    ],
)
def test_pii_mask_and_block_through_cte_or_subquery(settings, tmp_path: Path, query: str):
    db = tmp_path / "people_cte.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT, tier TEXT)")
    con.execute("INSERT INTO customers VALUES (1, 'alice@secret.test', 'gold')")
    con.commit()
    con.close()

    svc_mask = OntologyService(replace(settings, pii_result_mode="mask"))
    svc_mask.add_datasource("crm", f"sqlite:///{db}", scan=True)
    res_mask = svc_mask.run_sql(query, datasource="crm")
    assert res_mask["rows"] == [["***"]]
    assert len(res_mask["pii_masked_columns"]) == 1

    svc_redact = OntologyService(replace(settings, pii_result_mode="redact"))
    res_redact = svc_redact.run_sql(query, datasource="crm")
    assert res_redact["rows"] == [["[REDACTED]"]]

    svc_block = OntologyService(replace(settings, pii_result_mode="block"))
    with pytest.raises(OntologyError, match="blocked by PII result policy"):
        svc_block.run_sql(query, datasource="crm")


def test_pii_union_and_safe_count(settings, tmp_path: Path):
    db = tmp_path / "people_union.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT, tier TEXT)")
    con.execute("INSERT INTO customers VALUES (1, 'alice@secret.test', 'gold')")
    con.commit()
    con.close()

    svc_mask = OntologyService(replace(settings, pii_result_mode="mask"))
    svc_mask.add_datasource("crm", f"sqlite:///{db}", scan=True)

    union_res = svc_mask.run_sql(
        "SELECT tier AS val FROM customers UNION ALL SELECT email AS val FROM customers",
        datasource="crm",
    )
    assert union_res["rows"] == [["***"], ["***"]]

    count_res = svc_mask.run_sql("SELECT COUNT(email) AS cnt FROM customers", datasource="crm")
    assert count_res["rows"] == [[1]]
    assert "pii_masked_columns" not in count_res

