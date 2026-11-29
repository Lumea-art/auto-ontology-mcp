"""The local value index: filled by a scan, answered from, aged out, and kept clear of PII."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from auto_ontology_mcp.catalog import PiiPatterns
from auto_ontology_mcp.config import Settings
from auto_ontology_mcp.service import OntologyService


def _database(path) -> str:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE items (item_id INTEGER PRIMARY KEY, label TEXT, secret TEXT, n INTEGER)")
    rows = []
    for i in range(200):
        # label: 40 distinct values, the first five made common so they are the stored samples
        if i < 150:
            label = f"value {i % 5}"
        else:
            label = f"value {5 + (i - 150) % 35}"
        rows.append((i, label, f"secret {i % 5}", i % 7))
    con.executemany("INSERT INTO items VALUES (?, ?, ?, ?)", rows)
    con.commit()
    con.close()
    return f"sqlite:///{path}"


def _service(tmp_path, demo_db, **settings_kwargs) -> OntologyService:
    home = tmp_path / "home"
    settings = replace(
        Settings.from_env(), home=home, store_path=home / "ontology.db", token=None, vault=None,
        profile_sample_rows=200, **settings_kwargs,
    )
    svc = OntologyService(settings)
    svc.add_datasource("items", _database(demo_db))
    svc.save_table_terms(
        "items",
        [{
            "name": "Item",
            "description": "One item.",
            "columns": [
                {"column": "label", "display_name": "Label"},
                {"column": "secret", "display_name": "Secret"},
            ],
        }],
    )
    return svc


def _column(svc, name: str) -> dict:
    ds = svc.ds()
    table = next(t for t in svc.store.tables(ds["id"]) if t["name"] == "items")
    return next(c for c in svc.store.columns(table["id"]) if c["name"] == name)


def test_a_scan_indexes_the_values_of_a_small_text_column(tmp_path):
    svc = _service(tmp_path, tmp_path / "items.sqlite")
    svc.scan_datasource("items")

    label = _column(svc, "label")
    values = svc.store.column_values([label["id"]])
    assert label["value_index_complete"] == 1
    assert len(values[label["id"]]) == 40
    assert "value 39" in values[label["id"]]


def test_an_answerable_question_matches_an_indexed_value_without_a_remote_query(tmp_path, monkeypatch):
    svc = _service(tmp_path, tmp_path / "items.sqlite")
    svc.scan_datasource("items")

    def explode(*args, **kwargs):
        raise AssertionError("the local index should have answered this")

    monkeypatch.setattr(svc, "_run", explode)
    hits = svc._value_hits(svc.ds(), "value 39", [8])

    assert hits and hits[0]["column"] == "items.label"
    assert "value 39" in hits[0]["values"]


def test_a_catalog_past_its_age_falls_back_to_the_remote_probe(tmp_path, monkeypatch):
    svc = _service(tmp_path, tmp_path / "items.sqlite")
    svc.scan_datasource("items")
    ds = svc.ds()
    stale = (datetime.now(UTC) - timedelta(days=30)).replace(microsecond=0).isoformat()
    svc.store.update("datasource", ds["id"], {"scanned_at": stale})

    calls = []

    def fake_run(ds_arg, sql, max_rows=None):
        calls.append(sql)
        return [["value 39"]]

    monkeypatch.setattr(svc, "_run", fake_run)
    hits = svc._value_hits(svc.ds(), "value 39", [8])

    assert calls, "the stale index must not answer on its own"
    assert any(hit["column"] == "items.label" for hit in hits)


def test_a_pii_column_is_never_indexed(tmp_path):
    svc = _service(tmp_path, tmp_path / "items.sqlite")
    svc.scanner.scan(svc.ds(), pii=PiiPatterns.parse("items.secret"))

    secret = _column(svc, "secret")
    assert secret["pii"] == 1
    assert secret["value_index_complete"] == 0
    assert svc.store.column_values([secret["id"]]) == {}


def test_tagging_a_column_pii_later_deletes_its_indexed_values(tmp_path):
    svc = _service(tmp_path, tmp_path / "items.sqlite")
    svc.scan_datasource("items")
    secret = _column(svc, "secret")
    assert svc.store.column_values([secret["id"]]), "the scan indexed it before it was tagged"

    summary = svc.scanner.tag_pii(svc.ds(), PiiPatterns.parse("items.secret"))

    secret = _column(svc, "secret")
    assert summary["tagged"] and secret["pii"] == 1
    assert secret["value_index_complete"] == 0
    assert svc.store.column_values([secret["id"]]) == {}


def test_the_index_settings_are_read_and_clamped(monkeypatch):
    monkeypatch.setenv("AUTO_ONTOLOGY_VALUE_INDEX_MAX", "5000")
    monkeypatch.setenv("AUTO_ONTOLOGY_VALUE_INDEX_MAX_AGE_DAYS", "0")
    settings = Settings.from_env()
    assert settings.value_index_max == 1000
    assert settings.value_index_max_age_days == 1