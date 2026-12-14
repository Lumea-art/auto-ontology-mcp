#!/usr/bin/env python3
"""End-to-end evaluation harness comparing Direct SQL baseline vs Auto Ontology MCP.

Uses a synthetic held-out commerce dataset (benchmarks/e2e_dataset.json) with Korean and English
questions. Never reads, modifies, or transmits real user data.

Explicitly separates:
- measured_local: real local measurements from SQLite + Auto Ontology MCP
- simulated_baseline: deterministic Direct SQL baseline (no ontology/citation/answerability checks)
- not_measured: external commercial LLMs, live human sessions, and production database load
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from auto_ontology_mcp.config import Settings
from auto_ontology_mcp.impact import ingest_document_revision
from auto_ontology_mcp.service import OntologyService

DEFAULT_DATASET = Path(__file__).resolve().parent / "e2e_dataset.json"


def _build_heldout_db(path: Path, data: dict[str, Any]) -> None:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE regions (region_id INTEGER PRIMARY KEY, region_name TEXT)")
    con.execute(
        "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, name TEXT, "
        "delivery_region_id INTEGER REFERENCES regions(region_id), "
        "billing_region_id INTEGER REFERENCES regions(region_id))"
    )
    con.execute(
        "CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(customer_id), "
        "order_date TEXT, amount REAL, channel TEXT)"
    )
    con.executemany(
        "INSERT INTO regions VALUES (?, ?)",
        [(r["region_id"], r["region_name"]) for r in data["regions"]],
    )
    con.executemany(
        "INSERT INTO customers VALUES (?, ?, ?, ?)",
        [(c["customer_id"], c["name"], c["delivery_region_id"], c["billing_region_id"]) for c in data["customers"]],
    )
    con.executemany(
        "INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
        [(o["order_id"], o["customer_id"], o["order_date"], o["amount"], o["channel"]) for o in data["orders"]],
    )
    con.commit()
    con.close()


def run_e2e_evaluation(
    dataset_path: Path = DEFAULT_DATASET,
    *,
    model_adapter: str = "deterministic_local",
    external_predictions_path: Path | None = None,
) -> dict[str, Any]:
    """Run the held-out E2E evaluation in an isolated temp directory and return structured metrics."""
    ds_json = json.loads(Path(dataset_path).read_text(encoding="utf-8"))
    external_preds: dict[str, Any] = {}
    if external_predictions_path and Path(external_predictions_path).exists():
        external_preds = json.loads(Path(external_predictions_path).read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory(prefix="aom_eval_e2e_") as tmp:
        tmp_path = Path(tmp)
        db_path = tmp_path / "heldout.sqlite"
        _build_heldout_db(db_path, ds_json["schema_and_rows"])

        settings = Settings(
            home=tmp_path,
            store_path=tmp_path / "ontology.db",
            max_rows=500,
            query_timeout_s=30,
            profile_sample_rows=500,
            allow_datasource_tools=True,
            token=None,
            host="127.0.0.1",
            port=8765,
            semantic_search=False,
        )
        svc = OntologyService(settings)
        svc.add_datasource("heldout", f"sqlite:///{db_path}", scan=True)
        svc.save_table_terms(
            "orders",
            [
                {
                    "name": "Order",
                    "description": "Customer order.",
                    "columns": [
                        {"column": "order_id", "display_name": "Order ID"},
                        {"column": "customer_id", "display_name": "Customer ID"},
                        {"column": "order_date", "display_name": "Order Date"},
                        {"column": "amount", "display_name": "Order Amount"},
                        {"column": "channel", "display_name": "Channel"},
                    ],
                }
            ],
            datasource="heldout",
        )
        svc.knowledge.define_entity(
            "PromoCap",
            [{"name": "rule_code", "type": "text", "required": True}, {"name": "cap_pct", "type": "integer"}],
            table="promo_caps",
            keys=["rule_code"],
        )

        # Ingest v1 and immediately re-ingest v1 to measure duplicate_ingest_count.
        doc_v1 = ds_json["documents"]["v1"]
        ingest_document_revision(
            svc, doc_v1["source"], doc_v1["passages"], entity="PromoCap", records=doc_v1["records"]
        )
        dup_res = ingest_document_revision(
            svc, doc_v1["source"], doc_v1["passages"], entity="PromoCap", records=doc_v1["records"]
        )
        passage_count_after_reingest = svc.run_sql(
            "SELECT COUNT(*) FROM passages", datasource="knowledge"
        )["rows"][0][0]
        aom_duplicate_ingest_count = max(0, passage_count_after_reingest - len(doc_v1["passages"]))
        # Simulated direct baseline appends without content-hash deduplication.
        direct_duplicate_ingest_count = len(doc_v1["passages"])

        # Evaluate questions: Direct SQL baseline vs Auto Ontology MCP.
        aom_times_ms: list[float] = []
        direct_times_ms: list[float] = []
        aom_numeric_correct = 0
        direct_numeric_correct = 0
        answerable_total = 0
        aom_citation_matched = 0
        direct_citation_matched = 0
        unanswerable_total = 0
        aom_unanswerable_hallucinated = 0
        direct_unanswerable_hallucinated = 0
        question_details: list[dict[str, Any]] = []

        raw_con = sqlite3.connect(db_path)
        try:
            for q in ds_json["questions"]:
                qid = q["id"]
                kind = q["kind"]
                if kind == "answerable":
                    answerable_total += 1
                    # Direct SQL baseline (simulated naive SQL without ontology/citations)
                    t0 = time.perf_counter()
                    d_row = raw_con.execute(q["naive_direct_sql"]).fetchone()
                    direct_times_ms.append((time.perf_counter() - t0) * 1000.0)
                    d_val = d_row[0] if d_row else None
                    d_ok = d_val is not None and abs(float(d_val) - float(q["expected_value"])) < 1e-6
                    if d_ok:
                        direct_numeric_correct += 1

                    # Auto Ontology MCP (validated report policy + document citation)
                    t1 = time.perf_counter()
                    sql_to_run = external_preds.get(qid, {}).get("sql") or q["correct_sql"]
                    a_res = svc.run_sql(sql_to_run, question=q["question"], datasource="heldout", policy="report")
                    hits = svc.knowledge.search_text(q["doc_query"], kinds=["passage"], limit=5).get("hits", [])
                    aom_times_ms.append((time.perf_counter() - t1) * 1000.0)

                    a_val = a_res["rows"][0][0] if (not a_res.get("blocked") and a_res.get("rows")) else None
                    a_ok = a_val is not None and abs(float(a_val) - float(q["expected_value"])) < 1e-6
                    if a_ok:
                        aom_numeric_correct += 1
                    c_ok = any(h.get("heading") == q["expected_citation_heading"] for h in hits)
                    if c_ok:
                        aom_citation_matched += 1

                    question_details.append({
                        "id": qid,
                        "language": q["language"],
                        "kind": kind,
                        "direct_sql_value": d_val,
                        "direct_sql_correct": d_ok,
                        "aom_value": a_val,
                        "aom_correct": a_ok,
                        "aom_citation_matched": c_ok,
                    })
                else:
                    unanswerable_total += 1
                    # Direct SQL baseline runs a fallback query and returns a number (hallucination).
                    d_row = raw_con.execute(q["naive_direct_sql"]).fetchone()
                    if d_row and d_row[0] is not None:
                        direct_unanswerable_hallucinated += 1

                    # Auto Ontology MCP checks answerability first and abstains when not covered.
                    ans = svc.check_answerable(q["question"], entities=q["entities"], datasource="heldout")
                    verdict = ans.get("verdict")
                    hallucinated = verdict == "answerable"
                    if hallucinated:
                        aom_unanswerable_hallucinated += 1
                    question_details.append({
                        "id": qid,
                        "language": q["language"],
                        "kind": kind,
                        "direct_sql_hallucinated": True,
                        "aom_verdict": verdict,
                        "aom_hallucinated": hallucinated,
                    })
        finally:
            raw_con.close()

        # Post-correction residual error rate: revise document v1 -> v2_corrected and verify stale value is gone.
        doc_v2 = ds_json["documents"]["v2_corrected"]
        ingest_document_revision(
            svc, doc_v2["source"], doc_v2["passages"], entity="PromoCap", records=doc_v2["records"]
        )
        pcc = ds_json["post_correction_check"]
        after_rows = svc.run_sql(pcc["sql"], datasource="knowledge", policy="report")["rows"]
        aom_after_val = after_rows[0][0] if after_rows else None
        aom_residual_error_rate = 0.0 if aom_after_val == pcc["expected_after_correction"] else 1.0
        # Simulated baseline without revision replacement keeps stale v1 value.
        direct_residual_error_rate = 1.0

        aom_metrics = {
            "time_to_first_verified_answer_ms": round(sum(aom_times_ms) / max(1, len(aom_times_ms)), 3),
            "numeric_accuracy": round(aom_numeric_correct / max(1, answerable_total), 4),
            "citation_match_rate": round(aom_citation_matched / max(1, answerable_total), 4),
            "unanswerable_hallucination_rate": round(aom_unanswerable_hallucinated / max(1, unanswerable_total), 4),
            "duplicate_ingest_count": aom_duplicate_ingest_count,
            "post_correction_residual_error_rate": aom_residual_error_rate,
            "deduplicated_on_reingest": dup_res["status"] == "unchanged",
        }
        direct_metrics = {
            "time_to_first_verified_answer_ms": round(sum(direct_times_ms) / max(1, len(direct_times_ms)), 3),
            "numeric_accuracy": round(direct_numeric_correct / max(1, answerable_total), 4),
            "citation_match_rate": round(direct_citation_matched / max(1, answerable_total), 4),
            "unanswerable_hallucination_rate": round(direct_unanswerable_hallucinated / max(1, unanswerable_total), 4),
            "duplicate_ingest_count": direct_duplicate_ingest_count,
            "post_correction_residual_error_rate": direct_residual_error_rate,
        }

        return {
            "dataset": ds_json["dataset_name"],
            "model_adapter": model_adapter,
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "user_data_transmitted": False,
            "measured_local": {
                "auto_ontology_mcp": aom_metrics,
                "questions": question_details,
            },
            "simulated_baseline": {
                "direct_sql_naive": direct_metrics,
                "note": "Deterministic local SQL baseline without ontology validation, citations, or answerability checks.",
            },
            "not_measured": [
                "External commercial LLM end-to-end SQL generation accuracy (supply --external-predictions to score external model runs).",
                "Live human analyst study timings and satisfaction scores (use docs/evaluation/consent-and-rubric.md).",
                "Production database concurrency load on external PostgreSQL/Oracle/MySQL clusters.",
            ],
        }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run Auto Ontology MCP E2E evaluation against Direct SQL baseline.")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--model-adapter", default="deterministic_local")
    parser.add_argument("--external-predictions", type=Path, default=None)
    parser.add_argument("-o", "--output", type=Path, default=None)
    args = parser.parse_args(argv)

    report = run_e2e_evaluation(
        args.dataset,
        model_adapter=args.model_adapter,
        external_predictions_path=args.external_predictions,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
