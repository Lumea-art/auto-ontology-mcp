"""Ontology Trilogy adapter: connects Ontology Anything (I) -> Meta Ontology Lean (II) -> Auto Ontology MCP (III).

Explicitly separates formal mapping verification (Meta Ontology Lean) from live data checks
(Auto Ontology MCP SQL validation, containment, disputed facts, and ontology rule audits).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .impact import ingest_document_revision

if TYPE_CHECKING:  # pragma: no cover
    from .service import OntologyService


def ingest_ontology_anything(svc: "OntologyService", payload: dict[str, Any]) -> dict[str, Any]:
    """Ingest an ``ontology-anything -f auto_ontology_mcp`` JSON payload with deduplication and rule audit."""
    k = svc.knowledge
    k.ds()
    source = payload.get("source")
    passages = payload.get("passages") or []

    source_id: int | None = None
    doc_result: dict[str, Any] | None = None
    if source and passages:
        doc_result = ingest_document_revision(svc, source, passages)
        source_id = doc_result["source_id"]
    elif source:
        with k._write() as con:
            source_id = k._source_id(con, source)

    entities_defined: list[str] = []
    for ent in payload.get("entities") or []:
        k.define_entity(
            ent["name"],
            ent.get("columns") or [],
            description=ent.get("description"),
            table=ent.get("table"),
            keys=ent.get("keys"),
            synonyms=ent.get("synonyms"),
            ontology=ent.get("ontology"),
        )
        entities_defined.append(ent["name"])

    records_summary: dict[str, Any] = {}
    raw_records = payload.get("records") or {}
    if isinstance(raw_records, dict):
        items = list(raw_records.items())
    else:
        items = [(entry["entity"], entry.get("records") or []) for entry in raw_records]
    for ent_name, rows in items:
        if not rows:
            continue
        res = k.add_records(ent_name, rows, source=source_id or source, on_conflict="update")
        records_summary[ent_name] = {
            "inserted": len(res.get("inserted", [])),
            "updated": len(res.get("updated", [])),
            "unchanged": len(res.get("unchanged", [])),
        }

    concepts_saved: list[str] = []
    for c in payload.get("concepts") or []:
        k.save_concept(
            c["name"],
            c.get("description"),
            synonyms=c.get("synonyms"),
            relations=c.get("relations"),
            source=source_id or source,
            locator=c.get("locator"),
            evidence=c.get("evidence"),
            ontology=c.get("ontology"),
        )
        concepts_saved.append(c["name"])

    glossary_entries = payload.get("glossary") or []
    if glossary_entries:
        svc.save_glossary(glossary_entries, datasource="knowledge")

    held = payload.get("held") or []
    rule_audit = k.audit_rules()
    return {
        "stage": "ontology_anything_ingest",
        "source_id": source_id,
        "deduplicated": bool(doc_result["deduplicated"]) if doc_result else False,
        "document_status": doc_result["status"] if doc_result else ("registered" if source_id else "none"),
        "entities_defined": entities_defined,
        "records": records_summary,
        "concepts_saved": concepts_saved,
        "passages_count": len(passages),
        "held_facts_count": len(held),
        "held_facts": held,
        "rule_audit": {
            "enforced_rules": rule_audit["enforced_rules"],
            "stored_only_rules": rule_audit["stored_only_rules"],
            "violating_rows": rule_audit["violating_rows"],
        },
    }


def apply_meta_ontology_lean(
    svc: "OntologyService",
    payload: dict[str, Any],
    *,
    datasource: str = "knowledge",
) -> dict[str, Any]:
    """Apply Meta Ontology Lean checked mappings (term relations + joins) and separate mapping vs data verification."""
    k = svc.knowledge
    ds = svc.ds(datasource)

    relations_applied: list[dict[str, Any]] = []
    for rel in payload.get("term_relations") or []:
        src_term = rel.get("name") or rel.get("source_term") or rel.get("from")
        rel_type = rel["relation"]
        target = rel["target"]
        desc = rel.get("description") or "checked mapping (meta-ontology-lean)"
        k.save_concept(
            src_term,
            relations=[{"relation": rel_type, "target": target, "description": desc}],
        )
        relations_applied.append({
            "from": src_term,
            "relation": rel_type,
            "target": target,
            "proof_id": rel.get("proof_id"),
            "verification_layer": "lean_mapping_verified",
        })

    joins_applied: list[dict[str, Any]] = []
    data_checks: list[dict[str, Any]] = []
    for j in payload.get("relationships") or payload.get("joins") or []:
        src_col = j["source"]
        tgt_col = j["target"]
        desc = j.get("description") or "checked mapping (meta-ontology-lean)"
        added = svc.set_relationship(
            datasource=datasource,
            action="add",
            source=src_col,
            target=tgt_col,
            description=desc,
        )
        rel_obj = added.get("relationship") or {}
        if rel_obj.get("id"):
            svc.store.update("relationship", rel_obj["id"], {"verification_layer": "lean_mapping_verified"})
        joins_applied.append({
            "id": rel_obj.get("id"),
            "source": src_col,
            "target": tgt_col,
            "proof_id": j.get("proof_id"),
            "verification_layer": "lean_mapping_verified",
        })
        containment = rel_obj.get("containment")
        data_checks.append({
            "source": src_col,
            "target": tgt_col,
            "containment": containment,
            "data_verified": containment is not None and containment > 0.0,
            "note": (
                "Live data containment confirmed"
                if (containment is not None and containment > 0.0)
                else "Mapping verified in Lean, but live data has 0% containment or has not been checked"
            ),
        })

    return {
        "stage": "meta_ontology_lean_apply",
        "datasource": ds["name"],
        "mapping_verification": {
            "layer": "lean_mapping_verified",
            "relations_applied": relations_applied,
            "joins_applied": joins_applied,
        },
        "data_verification": {
            "layer": "runtime_data_check",
            "checked_joins": data_checks,
        },
    }


def query_trilogy(
    svc: "OntologyService",
    sql: str,
    *,
    datasource: str = "knowledge",
    question: str | None = None,
    policy: str = "report",
) -> dict[str, Any]:
    """Run a query and report formal mapping verification separately from live data verification."""
    ds = svc.ds(datasource)
    res = svc.run_sql(sql, question=question, datasource=datasource, policy=policy)

    # Identify which registered relationships in this datasource have Lean formal mapping verification.
    rels = svc.store.all(
        "SELECT r.id, r.description, r.verification_layer, r.status, "
        "st.name || '.' || sc.name AS source_col, tt.name || '.' || tc.name AS target_col "
        "FROM relationship r "
        "JOIN catalog_column sc ON sc.id = r.source_column_id "
        "JOIN catalog_table st ON st.id = sc.table_id "
        "JOIN catalog_column tc ON tc.id = r.target_column_id "
        "JOIN catalog_table tt ON tt.id = tc.table_id "
        "WHERE r.datasource_id = ?",
        (ds["id"],),
    )
    lean_joins = [
        {"source": r["source_col"], "target": r["target_col"], "status": r["status"], "description": r["description"]}
        for r in rels
        if r.get("verification_layer") == "lean_mapping_verified"
    ]
    rule_audit = svc.knowledge.audit_rules() if svc.knowledge.is_knowledge(ds) else {"violating_rows": []}

    return {
        "datasource": ds["name"],
        "policy": policy,
        "sql": sql,
        "columns": res.get("columns", []),
        "rows": res.get("rows", []),
        "row_count": res.get("row_count", 0),
        "mapping_verification": {
            "layer": "lean_mapping_verified",
            "verified_joins": lean_joins,
            "verified_join_count": len(lean_joins),
            "scope_note": "Formal schema/mapping soundness proved in Meta Ontology Lean; does not guarantee live row cleanliness.",
        },
        "data_verification": {
            "layer": "runtime_data_check",
            "blocked": res.get("blocked", False),
            "errors": res.get("errors", []),
            "warnings": res.get("warnings", []),
            "disputed_warnings": res.get("disputed_warnings", []),
            "rule_violations_count": len(rule_audit.get("violating_rows", [])),
            "scope_note": "Checked at query time against live SQLite data, value profiles, disputes, and ontology rules.",
        },
    }
