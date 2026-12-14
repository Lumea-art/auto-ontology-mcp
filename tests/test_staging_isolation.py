"""Criterion 1 tests: shared store rollback preservation, ownership, cross-process write isolation, crash recovery."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from auto_ontology_mcp.errors import OntologyError
from auto_ontology_mcp.service import OntologyService


def _seed_ledger(svc: OntologyService) -> None:
    svc.knowledge.define_entity(
        "Ledger",
        [{"name": "entry_key", "type": "text"}, {"name": "amount", "type": "integer"}],
        table="ledger",
        keys=["entry_key"],
    )
    svc.knowledge.add_records("Ledger", [{"entry_key": "base", "amount": 100}], source={"title": "seed"})


def test_ownership_blocks_other_owner_from_commit_or_rollback(settings):
    svc_a = OntologyService(settings)
    svc_b = OntologyService(settings)
    _seed_ledger(svc_a)

    begun = svc_a.staging.begin("alice-job", owner="alice")
    assert begun["owner"] == "alice"

    with pytest.raises(OntologyError, match="already open"):
        svc_b.staging.begin("bob-job", owner="bob")
    with pytest.raises(OntologyError, match="owned by alice"):
        svc_b.staging.verify(owner="bob")
    with pytest.raises(OntologyError, match="owned by alice"):
        svc_b.staging.rollback(owner="bob")
    with pytest.raises(OntologyError, match="owned by alice"):
        svc_b.staging.commit(force=True, owner="bob")

    # Owner alice can roll back cleanly.
    rb = svc_a.staging.rollback("alice abort", owner="alice")
    assert rb["rolled_back"] is True
    assert "recovery_scope" in rb
    assert "vault_originals" in rb["recovery_scope"]["not_in_snapshot"]


def test_exclusive_staging_blocks_non_owner_writes(settings):
    svc_a = OntologyService(settings)
    svc_b = OntologyService(settings)
    _seed_ledger(svc_a)

    svc_a.staging.begin("exclusive-batch", owner="alice", exclusive=True)
    with pytest.raises(OntologyError, match="exclusively locked"):
        svc_b.knowledge.add_records("Ledger", [{"entry_key": "b1", "amount": 900}], source={"title": "b"})

    # Owner can still write.
    svc_a.principal = "alice"
    svc_a.knowledge.add_records("Ledger", [{"entry_key": "a1", "amount": 200}], source={"title": "a"})
    svc_a.staging.rollback(owner="alice")

    # After rollback, B can write again.
    svc_b.knowledge.add_records("Ledger", [{"entry_key": "b1", "amount": 900}], source={"title": "b"})
    rows = svc_b.run_sql("SELECT entry_key, amount FROM ledger ORDER BY entry_key", datasource="knowledge")["rows"]
    assert rows == [["b1", 900], ["base", 100]]


def test_multiprocess_write_isolation_and_sigkill_crash_recovery(settings, tmp_path: Path):
    """Two OS processes share a store: A opens staging, B commits 900, A is SIGKILLed, then recovery preserves 900."""
    svc = OntologyService(settings)
    _seed_ledger(svc)

    ready_file = tmp_path / "proc_a_ready.json"
    env = dict(os.environ)
    env["AUTO_ONTOLOGY_HOME"] = str(settings.home)
    env["AUTO_ONTOLOGY_STORE"] = str(settings.store_path)
    env["AUTO_ONTOLOGY_SEMANTIC"] = "0"

    proc_a_code = f"""
import json, time
from pathlib import Path
from auto_ontology_mcp.config import Settings
from auto_ontology_mcp.service import OntologyService

svc = OntologyService(Settings.from_env())
svc.staging.begin("proc-a-batch", owner="proc-a")
svc.principal = "proc-a"
svc.knowledge.add_records("Ledger", [{{"entry_key": "from_a", "amount": 777}}], source={{"title": "a"}})
Path({str(ready_file)!r}).write_text(json.dumps({{"pid": svc.staging.status()["pid"]}}), encoding="utf-8")
time.sleep(60)
"""
    proc_a = subprocess.Popen([sys.executable, "-c", proc_a_code], env=env)
    try:
        deadline = time.monotonic() + 15.0
        while not ready_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready_file.exists(), "Process A did not signal ready in time"

        # Process B commits row 900 in a separate OS process while Process A's staging is open.
        proc_b_code = """
from auto_ontology_mcp.config import Settings
from auto_ontology_mcp.service import OntologyService

svc = OntologyService(Settings.from_env())
svc.knowledge.add_records("Ledger", [{"entry_key": "from_b", "amount": 900}], source={"title": "b"})
"""
        res_b = subprocess.run([sys.executable, "-c", proc_b_code], env=env, capture_output=True, text=True, check=False)
        assert res_b.returncode == 0, res_b.stderr

        # While Process A is alive, status shows owner_alive=True and stale=False.
        st_alive = svc.staging.status()
        assert st_alive["open"] is True
        assert st_alive["owner_alive"] is True
        assert st_alive["stale"] is False
        assert st_alive["external_writes"] >= 1

        # Abnormally terminate Process A with SIGKILL.
        os.kill(proc_a.pid, signal.SIGKILL)
        proc_a.wait(timeout=5)
    finally:
        if proc_a.poll() is None:
            proc_a.kill()
            proc_a.wait(timeout=5)

    # After Process A dies, status detects stale staging and recover() rolls back A while preserving B's row 900.
    st_dead = svc.staging.status()
    assert st_dead["open"] is True
    assert st_dead["owner_alive"] is False
    assert st_dead["stale"] is True

    rec = svc.staging.recover("process A crashed")
    assert rec["rolled_back"] is True
    assert rec["recovered"] is True
    assert rec["preserved_external_writes"] >= 1

    rows = svc.run_sql("SELECT entry_key, amount FROM ledger ORDER BY entry_key", datasource="knowledge")["rows"]
    by_key = {r[0]: r[1] for r in rows}
    assert by_key["base"] == 100
    assert by_key["from_b"] == 900
    assert "from_a" not in by_key
