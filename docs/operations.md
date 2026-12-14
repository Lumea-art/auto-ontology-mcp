# Operations, Security, and Configuration Guide

This guide covers configuring execution policies, tool presets, per-user RBAC access control, PII result protection, source authority governance, and change impact tracking in **Auto Ontology MCP**.

## Quick First Run

Initialize the demo database, promotion knowledge, and join error-correction comparison in one command:

```bash
auto-ontology-mcp init --preset analyst --policy verify
auto-ontology-mcp demo --compare --promotions
auto-ontology-mcp answer "2024년 매출과 프로모션 조건을 배송지 기준으로 알려줘" --policy report
```

## Execution Policies (`AUTO_ONTOLOGY_EXECUTION_POLICY`)

| Policy | Behavior | Recommended Use |
| --- | --- | --- |
| `explore` (default) | Runs read-only SQL and attaches validation warnings. | Interactive exploration and schema debugging. |
| `verify` | Validates SQL (including joins and value probes) before execution; blocks queries with validation errors and returns `blocked: true` with no misleading numbers. | Daily analyst Q&A and automated workflows. |
| `report` | Strictest mode: blocks on validation errors, enforces `authorized=true` on the knowledge store, defaults staging `max_disputed_increase=0`, and returns `term_review_status`, `applied_joins`, and `verification_questions`. | Scheduled KPI reports and executive dashboards. |

## Tool Presets (`AUTO_ONTOLOGY_TOOL_PRESET`)

- `readonly`: Strictly read-only tools (excludes `save_example_query` and all write/staging/modeling tools).
- `answer`: Default question-answering group.
- `analyst`: `answer` + read-only knowledge tools (`search_text`, `get_source`, `list_terms`, `recent_changes`, `list_conflicts`).
- `modeler`: `answer` + `model` tools.
- `knowledge`: `answer` + `knowledge` tools.
- `admin` / `all`: Full toolset.

## Per-User Access Control (`AUTO_ONTOLOGY_ACCESS_POLICY`, `AUTO_ONTOLOGY_USER`)

Configure a JSON or YAML access policy file mapping users to roles (`viewer`, `analyst`, `modeler`, `admin`), allowed datasource globs, optional per-tool allow/deny overrides, and HTTP bearer tokens:

```json
{
  "default_deny": true,
  "users": {
    "alice": { "role": "viewer", "datasources": ["demo", "sales_*"], "token": "tok-alice" },
    "bob": { "role": "admin", "datasources": ["*"], "token": "tok-bob" }
  }
}
```

## PII Result Protection (`AUTO_ONTOLOGY_PII_RESULT_MODE`)

- `allow` (default for backwards compatibility): returns query rows as selected while masking PII in logs and probes.
- `mask`: replaces PII-tagged column values in `run_sql` output with `***` and lists `pii_masked_columns`.
- `redact`: replaces PII-tagged column values with `[REDACTED]`.
- `block`: refuses queries whose output projection includes any PII-tagged column.

## Source Authority & Ontology Rules

- Ingestor-submitted `authority` is stored as `claimed_authority`.
- Admins verify source authority separately via `Knowledge.verify_source_authority(source_id, verified_authority, verified_by)`. Conflict resolution prioritizes `verified_authority` and flags `authority_mismatch` when a low-trust source claims a higher grade.
- `Knowledge.audit_rules()` and `import_ontology()` classify rules into `enforced_rules` (`required`, `enum`, `pattern`), `stored_only_rules` (`subclass_of`, `disjoint_with`, `cardinality`, `unit`, `iri`, `same_as`), and `violating_rows`.

## Change Detection & Selective Revalidation

- `ingest_document_revision()` deduplicates identical re-ingestions via SHA-256 content hash, replaces passages in place on revision, logs a `change_event`, and traces impacted facts, queries, and reports.
- `scan_and_detect_schema_changes()` and `update_metric_and_track_impact()` record schema and metric diffs and let `revalidate_impacted()` selectively re-run only impacted golden queries, example queries, and registered reports.
