# End-to-End Evaluation Protocol

## Running the Local Held-Out Evaluation

The held-out evaluation runs in an isolated temporary directory on synthetic data (`benchmarks/e2e_dataset.json`) and never reads, modifies, or transmits real user data:

```bash
uv run python benchmarks/eval_e2e.py -o docs/evaluation/local_e2e_report.json
```

## Metrics Measured

1. `time_to_first_verified_answer_ms`: wall time to produce a verified numeric answer + document citation.
2. `numeric_accuracy`: fraction of answerable Korean and English questions matching ground-truth values.
3. `citation_match_rate`: fraction of answers citing the exact supporting document heading/locator.
4. `unanswerable_hallucination_rate`: fraction of unanswerable questions (e.g. ROAS, CAC) where the system still outputs a number instead of abstaining.
5. `duplicate_ingest_count`: duplicate passages created when the same document is re-ingested.
6. `post_correction_residual_error_rate`: fraction of queries still returning stale values after a document revision is ingested.

## Distinguishing Measured, Simulated, and Unmeasured Results

Every report separates:
- `measured_local`: real measurements from running Auto Ontology MCP locally against SQLite.
- `simulated_baseline`: deterministic Direct SQL baseline (no ontology validation, citations, or answerability checks).
- `not_measured`: external commercial LLM end-to-end runs, live human study sessions, and production database cluster load.

## Model-by-Model Evaluation

To evaluate an external model without transmitting real user data, run the model against the synthetic prompts in `benchmarks/e2e_dataset.json`, save its SQL predictions to a JSON file (`{"q_ko_delivery_rev": {"sql": "..."}, ...}`), and score it locally:

```bash
uv run python benchmarks/eval_e2e.py \
  --model-adapter custom-model-name \
  --external-predictions /path/to/predictions.json \
  -o docs/evaluation/model_report.json
```
