"""Criterion 10 tests: end-to-end Trilogy flow (Ontology Anything -> Meta Ontology Lean -> Auto Ontology MCP) with separate mapping vs data verification."""

from __future__ import annotations

from auto_ontology_mcp.service import OntologyService
from auto_ontology_mcp.trilogy import apply_meta_ontology_lean, ingest_ontology_anything, query_trilogy


def test_trilogy_full_flow_and_separate_mapping_vs_data_verification(settings):
    svc = OntologyService(settings)

    # Stage I: Ontology Anything extraction payload (two groups + ontology rules + held fact).
    oa_payload = {
        "source": {
            "title": "Q4 Staff & Promo Extract",
            "kind": "pdf",
            "uri": "oa://q4-staff-promo",
            "authority": "primary",
            "original_text": "# Staff\nAda and Grace are in both HR and Sales.",
        },
        "entities": [
            {
                "name": "Person",
                "table": "persons",
                "columns": [
                    {"name": "name", "type": "text", "required": True},
                    {"name": "tier", "type": "text", "enum": ["gold", "silver"]},
                ],
                "keys": ["name"],
                "ontology": {"subclass_of": "Agent"},
            },
            {
                "name": "Employee",
                "table": "employees",
                "columns": [
                    {"name": "name", "type": "text", "required": True},
                    {"name": "dept", "type": "text"},
                ],
                "keys": ["name"],
            },
        ],
        "records": {
            "Person": [
                {"name": "Ada", "tier": "gold", "_status": "authorized", "_locator": "p.1"},
                {"name": "Grace", "tier": "bronze", "_status": "authorized", "_locator": "p.2"},  # violates enum!
            ],
            "Employee": [
                {"name": "Ada", "dept": "Analytics", "_status": "authorized", "_locator": "p.1"},
                {"name": "Grace", "dept": "Finance", "_status": "authorized", "_locator": "p.2"},
            ],
        },
        "passages": [
            {"heading": "Staff", "locator": "p.1", "text": "Ada leads Analytics; Grace leads Finance.", "terms": ["Person", "Employee"]}
        ],
        "held": [{"claim": "Linus may join Q1", "reason": "unconfirmed"}],
    }
    ing = ingest_ontology_anything(svc, oa_payload)
    assert ing["stage"] == "ontology_anything_ingest"
    assert set(ing["entities_defined"]) == {"Person", "Employee"}
    assert ing["held_facts_count"] == 1
    assert len(ing["rule_audit"]["violating_rows"]) == 1
    assert ing["rule_audit"]["violating_rows"][0]["value"] == "bronze"

    # Re-ingesting identical Ontology Anything output deduplicates cleanly.
    ing_dup = ingest_ontology_anything(svc, oa_payload)
    assert ing_dup["deduplicated"] is True
    assert ing_dup["document_status"] == "unchanged"

    # Stage II: Meta Ontology Lean checked mapping export.
    mol_payload = {
        "term_relations": [
            {"name": "Person", "relation": "same_as", "target": "Employee", "proof_id": "lean_thm_person_emp"}
        ],
        "relationships": [
            {
                "source": "persons.name",
                "target": "employees.name",
                "description": "Person same_as Employee (checked in Lean)",
                "proof_id": "lean_thm_join_name",
            }
        ],
    }
    applied = apply_meta_ontology_lean(svc, mol_payload, datasource="knowledge")
    assert applied["mapping_verification"]["layer"] == "lean_mapping_verified"
    assert len(applied["mapping_verification"]["joins_applied"]) == 1
    assert applied["data_verification"]["layer"] == "runtime_data_check"
    assert applied["data_verification"]["checked_joins"][0]["containment"] == 1.0
    assert applied["data_verification"]["checked_joins"][0]["data_verified"] is True

    # Stage III: Auto Ontology MCP query distinguishes formal Lean mapping verification from live data check.
    qres = query_trilogy(
        svc,
        "SELECT p.name, p.tier, e.dept FROM persons p JOIN employees e ON e.name = p.name ORDER BY p.name",
        datasource="knowledge",
        policy="report",
    )
    assert qres["rows"] == [["Ada", "gold", "Analytics"], ["Grace", "bronze", "Finance"]]
    assert qres["mapping_verification"]["layer"] == "lean_mapping_verified"
    assert qres["mapping_verification"]["verified_join_count"] == 1
    assert qres["data_verification"]["layer"] == "runtime_data_check"
    assert qres["data_verification"]["blocked"] is False
    # Mapping was formally verified in Lean, yet live data check still flags the 1 enum violation ('bronze')!
    assert qres["data_verification"]["rule_violations_count"] == 1
