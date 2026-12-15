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

- `readonly`: Strictly read-only tools (excludes `save_example_query` and all write/staging/modeling tools); includes `analyze_impact`, `list_change_events` and `audit_rules`.
- `answer`: Default question-answering group.
- `analyst`: `answer` + read-only review tools (`search_text`, `get_source`, `list_terms`, `recent_changes`, `list_conflicts`, `analyze_impact`, `list_change_events`, `audit_rules`).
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

Role tool sets (`security.ROLE_TOOLS`): `viewer` gets the read-only tools, `analyst` adds `save_example_query`, `modeler` adds the modeling, knowledge-write, trilogy (`ingest_ontology_anything`, `apply_lean_mappings`) and impact-write (`register_report`, `revalidate_impacted`) tools, and `admin` gets everything. `verify_source_authority` is admin only, so whoever ingests a source cannot approve its authority. `tests/test_tool_registry.py` fails when a role, preset or group names a tool the server does not register.

## PII Result Protection (`AUTO_ONTOLOGY_PII_RESULT_MODE`)

- `allow` (default for backwards compatibility): returns query rows as selected while masking PII in logs and probes.
- `mask`: replaces PII-tagged column values in `run_sql` output with `***` and lists `pii_masked_columns`.
- `redact`: replaces PII-tagged column values with `[REDACTED]`.
- `block`: refuses queries whose output projection includes any PII-tagged column.

## Source Authority & Ontology Rules

- Ingestor-submitted `authority` is stored as `claimed_authority`.
- An admin verifies it separately; conflict resolution then uses `verified_authority` and flags `authority_mismatch` when a source claimed a higher grade:

  ```bash
  auto-ontology-mcp verify-authority 3 secondary --by "Data Steward" --note "blog repost of the filing"
  ```

  MCP: `verify_source_authority(source_id=3, authority="secondary", verified_by="Data Steward")`.
- `audit_rules` classifies rules into `enforced_rules` (`required`, `enum`, `pattern`), `stored_only_rules` (`subclass_of`, `disjoint_with`, `cardinality`, `unit`, `iri`, `same_as`), and lists `violating_rows`. Patterns use Ontology Anything's Rust regex syntax: Unicode classes such as `\p{Lu}` and `\P{N}` are checked, the older `{"params": {"pattern": ...}}` form is read too, and a pattern Python cannot express (such as the script class `\p{Han}`) is skipped and listed in `stored_only_rules` with `reason: pattern_not_supported`, as Ontology Anything skips patterns it cannot compile:

  ```bash
  auto-ontology-mcp audit-rules --entity Person
  ```

## Change Detection & Selective Revalidation

- Re-ingesting an identical document is deduplicated by SHA-256 content hash; a revision replaces its passages in place, logs a `change_event`, and returns its `source_id`.
- `analyze_impact` names the facts, example queries, golden queries and registered reports a change touches; `revalidate_impacted` takes the same arguments and re-runs only those, counting the unrelated ones it skipped. `register_report` adds a recurring report to that tracking; `list_change_events` shows document, schema and metric changes.

```bash
auto-ontology-mcp impact --source-id 3 --table orders               # what the change touches
auto-ontology-mcp impact --source-id 3 --table orders --revalidate  # re-run only those
auto-ontology-mcp impact --term "Net Revenue" --datasource sales
```

## Ontology Trilogy

```bash
ontology-anything extract minutes.pdf -f auto_ontology_mcp -o minutes.json
auto-ontology-mcp trilogy ingest minutes.json            # MCP: ingest_ontology_anything(payload=<file text>)
auto-ontology-mcp trilogy apply-lean lean_mappings.json  # MCP: apply_lean_mappings(mappings=<file text>)
```

Malformed JSON, an empty payload, or an entity, passage or join missing a required key is refused with a message naming what to fix; nothing is written. See [docs/trilogy/README.md](trilogy/README.md) for the payload shapes.
