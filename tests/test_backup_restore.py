"""Criterion 2 tests: consistent backup/restore of 2 SQLite stores + originals, vector rebuild, failure rollback."""

from __future__ import annotations

from pathlib import Path

import pytest

from auto_ontology_mcp.backup import create_backup, restore_backup, verify_backup
from auto_ontology_mcp.demo_knowledge import seed_demo_knowledge
from auto_ontology_mcp.errors import OntologyError
from auto_ontology_mcp.service import OntologyService


def test_consistent_backup_restore_and_index_rebuild(settings, tmp_path: Path):
    svc = OntologyService(settings)
    seed_demo_knowledge(svc)
    svc.knowledge.define_entity("Metric", [{"name": "key", "type": "text"}, {"name": "val", "type": "integer"}], table="metrics", keys=["key"])
    svc.knowledge.add_records("Metric", [{"key": "rev_q3", "val": 4200}], source={"title": "q3_note", "original_text": "# Q3\nRevenue 4200."})

    backup_dir = tmp_path / "backup_01"
    created = create_backup(svc, backup_dir, label="pre-change")
    assert created["file_count"] >= 3
    assert created["originals_count"] >= 4
    scope = created["recovery_scope"]
    assert "ontology.db" in scope["included"]
    assert "knowledge.sqlite" in scope["included"]
    assert "originals" in scope["included"]
    assert "vector_index" in scope["rebuilt_on_restore"]
    assert "registered_databases" in scope["excluded"]

    check = verify_backup(backup_dir)
    assert check["valid"] is True
    assert check["problems"] == []

    # Mutate live store and delete an original file after backup.
    svc.knowledge.add_records("Metric", [{"key": "rev_q3", "val": 99999}], on_conflict="update")
    svc.knowledge.add_records("Metric", [{"key": "rogue", "val": 1}])
    originals_before = sorted(p.name for p in svc.knowledge.originals_dir.rglob("*") if p.is_file())
    for p in list(svc.knowledge.originals_dir.rglob("*")):
        if p.is_file():
            p.unlink()
    assert not any(svc.knowledge.originals_dir.rglob("*.md"))

    # Restore from backup and verify both stores, originals, FTS and vector index are restored.
    restored = restore_backup(svc, backup_dir, rebuild_vectors=True)
    assert restored["restored"] is True
    assert restored["fts_index_rebuilt"] is True
    assert restored["vector_index_rebuilt"] is True
    assert restored["originals_restored"] == created["originals_count"]

    rows = svc.run_sql("SELECT key, val FROM metrics ORDER BY key", datasource="knowledge")["rows"]
    assert rows == [["rev_q3", 4200]]
    originals_after = sorted(p.name for p in svc.knowledge.originals_dir.rglob("*") if p.is_file())
    assert originals_after == originals_before
    # FTS search still works after rebuild.
    hits = svc.knowledge.search_text("Lakeshore")
    assert hits["hits"]


def test_corrupted_backup_is_rejected_without_touching_live_data(settings, tmp_path: Path):
    svc = OntologyService(settings)
    svc.knowledge.define_entity("Item", [{"name": "name", "type": "text"}], table="items", keys=["name"])
    svc.knowledge.add_records("Item", [{"name": "v1"}], source={"title": "doc1", "original_text": "hello v1"})

    backup_dir = tmp_path / "backup_corrupt"
    create_backup(svc, backup_dir)

    # Mutate live store to v2.
    svc.knowledge.add_records("Item", [{"name": "v2"}])

    # Tamper with backup file.
    (backup_dir / "knowledge.sqlite").write_bytes(b"corrupted-bytes")
    check = verify_backup(backup_dir)
    assert check["valid"] is False
    assert any("checksum mismatch" in p for p in check["problems"])

    with pytest.raises(OntologyError, match="Backup verification failed"):
        restore_backup(svc, backup_dir)

    # Live data must be untouched.
    rows = svc.run_sql("SELECT name FROM items ORDER BY name", datasource="knowledge")["rows"]
    assert rows == [["v1"], ["v2"]]


def test_mid_restore_failure_rolls_back_to_pre_restore_state(settings, tmp_path: Path):
    svc = OntologyService(settings)
    svc.knowledge.define_entity("Item", [{"name": "name", "type": "text"}], table="items", keys=["name"])
    svc.knowledge.add_records("Item", [{"name": "v1"}], source={"title": "doc1", "original_text": "orig v1"})

    backup_dir = tmp_path / "backup_good"
    create_backup(svc, backup_dir)

    # Advance live state to v2 with a new original file.
    svc.knowledge.add_records("Item", [{"name": "v2"}], source={"title": "doc2", "original_text": "orig v2"})

    def boom(stage: str) -> None:
        if stage == "after_ontology":
            raise RuntimeError("simulated disk error mid-restore")

    with pytest.raises(OntologyError, match="rolled back live stores and originals to pre-restore state"):
        restore_backup(svc, backup_dir, fail_hook=boom)

    # Live state must still be at v2 (both SQLite stores and originals intact).
    rows = svc.run_sql("SELECT name FROM items ORDER BY name", datasource="knowledge")["rows"]
    assert rows == [["v1"], ["v2"]]
    orig_names = [p.name for p in svc.knowledge.originals_dir.rglob("*.md")]
    assert any("doc2" in n for n in orig_names)
