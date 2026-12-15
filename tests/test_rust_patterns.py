"""Pattern constraints in Rust regex syntax, as Ontology Anything writes them (mission 158 counterexample)."""

from __future__ import annotations

import json

from fastmcp import Client

from auto_ontology_mcp.rust_regex import compile_pattern
from auto_ontology_mcp.server import build_server
from auto_ontology_mcp.service import OntologyService


def test_unicode_classes_compile_like_rust():
    upper = compile_pattern(r"^\p{Lu}+$")
    assert upper.search("ÉCOLE") and not upper.search("École")
    assert compile_pattern(r"^\p{Uppercase_Letter}\p{Ll}*$").search("Ärger")
    assert compile_pattern(r"^[\p{L}\d ]+$").search("서울 2026")
    assert not compile_pattern(r"^\P{N}+$").search("abc1")
    assert compile_pattern(r"^\pL+$").search("한글")
    assert compile_pattern(r"^\p{gc=Nd}+$").search("٣٤")


def test_patterns_re_cannot_express_are_skipped():
    assert compile_pattern(r"^\p{Han}+$") is None  # scripts are not general categories
    assert compile_pattern(r"[\P{L}]") is None
    assert compile_pattern("(unclosed") is None


def _seed(svc: OntologyService, constraints: list) -> None:
    svc.knowledge.define_entity(
        "Code",
        [{"name": "label", "type": "text", "constraints": constraints}, {"name": "note", "type": "text"}],
    )
    svc.knowledge.add_records("Code", [{"label": "ABC", "note": "ok"}, {"label": "abc", "note": "bad"}])


def test_audit_rules_checks_rust_and_legacy_patterns_without_stopping(settings):
    svc = OntologyService(settings)
    _seed(svc, [{"pattern": r"^\p{Lu}+$"}, {"params": {"pattern": "^[A-Z]{3}$"}}, {"pattern": r"^\p{Han}+$"}, "free text"])
    audit = svc.knowledge.audit_rules("Code")
    enforced = [r["value"] for r in audit["enforced_rules"] if r["rule"] == "pattern"]
    assert enforced == [r"^\p{Lu}+$", "^[A-Z]{3}$"]
    assert [(v["value"], v["expected"]) for v in audit["violating_rows"]] == [("abc", r"^\p{Lu}+$"), ("abc", "^[A-Z]{3}$")]
    skipped = [r for r in audit["stored_only_rules"] if r["rule"] == "pattern"]
    assert skipped == [{"entity": "Code", "column": "label", "rule": "pattern", "value": r"^\p{Han}+$", "reason": "pattern_not_supported"}]
    assert any(r["rule"] == "constraints" and r["value"] == "free text" for r in audit["stored_only_rules"])


async def test_trilogy_ingest_and_audit_tool_survive_rust_patterns(settings):
    payload = {
        "entities": [{"name": "Code", "columns": [{"name": "label", "type": "text", "constraints": [{"pattern": r"^\p{Lu}+$"}]}]}],
        "records": {"Code": [{"label": "ABC"}, {"label": "abc"}]},
    }
    async with Client(build_server(settings)) as client:
        ing = (await client.call_tool("ingest_ontology_anything", {"payload": json.dumps(payload)})).data
        assert [v["value"] for v in ing["rule_audit"]["violating_rows"]] == ["abc"]
        audit = (await client.call_tool("audit_rules", {"entity": "Code"})).data
        assert [v["value"] for v in audit["violating_rows"]] == ["abc"]
