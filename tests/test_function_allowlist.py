"""Functions are allowed by name, not refused by name: what sqlglot and functions.py do not know is blocked."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from auto_ontology_mcp.service import OntologyError
from auto_ontology_mcp.sqlcheck import SqlGuardError, guard_readonly, guard_sources

REFUSED = json.loads((Path(__file__).parent / "data" / "guard_functions.json").read_text(encoding="utf-8"))["refused"]

# One common call per entry; each dialect's everyday text, date, number, JSON, window, statistics and search functions.
COMMON = {
    "postgres": """
        generate_series(1, 3) | to_char(d, 'YYYY-MM') | date_trunc('month', d) | age(d) | age(d, e) | extract(year FROM d)
        date_part('dow', d) | make_date(2024, 1, 1) | to_date(t, 'YYYY') | date_bin('1 day', d, e) | now() | clock_timestamp()
        split_part(t, '-', 1) | regexp_replace(t, 'a', 'b') | regexp_matches(t, 'a') | string_to_array(t, ',') | btrim(t)
        format('%s', t) | initcap(t) | left(t, 2) | md5(t) | position('a' in t) | concat_ws('-', t, t) | quote_literal(t)
        round(n, 2) | width_bucket(n, 0, 10, 5) | greatest(n, 1) | mod(n, 2) | gcd(4, 6) | power(n, 2) | ln(n)
        string_agg(t, ',') | array_agg(n) | bool_or(n > 1) | percentile_cont(0.5) WITHIN GROUP (ORDER BY n) | corr(n, m)
        regr_slope(n, m) | stddev_samp(n) | mode() WITHIN GROUP (ORDER BY n) | count(*) FILTER (WHERE n > 1)
        row_number() OVER (ORDER BY n) | lag(n) OVER (ORDER BY d) | ntile(4) OVER (ORDER BY n) | first_value(n) OVER (ORDER BY d)
        jsonb_extract_path_text(j, 'a') | jsonb_array_elements(j) | jsonb_build_object('a', n) | jsonb_agg(n) | json_typeof(j)
        jsonb_path_query_first(j, '$.a') | jsonb_object_keys(j) | j ->> 'a' | array_length(a, 1) | unnest(a) | cardinality(a)
        to_tsvector('simple', t) @@ plainto_tsquery('a') | ts_rank(to_tsvector(t), websearch_to_tsquery('a')) | ts_headline(t, to_tsquery('a'))
        similarity(t, 'a') | unaccent(t) | st_distance(g, g) | cosine_distance(v, v) | pg_typeof(n) | pg_catalog.lower(t) | "upper"(t)
    """,
    "mysql": """
        date_format(d, '%Y-%m') | str_to_date(t, '%Y') | datediff(d, e) | timestampdiff(DAY, d, e) | last_day(d) | yearweek(d)
        unix_timestamp(d) | from_unixtime(n) | curdate() | date_add(d, INTERVAL 1 DAY) | quarter(d) | convert_tz(d, 'UTC', 'UTC')
        substring_index(t, '-', 1) | find_in_set('a', t) | field(t, 'a', 'b') | elt(1, t) | locate('a', t) | regexp_like(t, 'a')
        group_concat(t) | ifnull(n, 0) | if(n > 1, 1, 0) | format(n, 2) | truncate(n, 1) | conv(n, 10, 2) | crc32(t)
        json_extract(j, '$.a') | json_unquote(j) | json_contains(j, '1') | json_length(j) | json_arrayagg(n) | j -> '$.a'
        rank() OVER (ORDER BY n) | std(n) | match(t) against ('a') | inet_aton(t) | sha2(t, 256)
    """,
    "sqlite": """
        strftime('%Y', d) | julianday(d) | date(d, '+1 day') | datetime('now') | unixepoch(d) | substr(t, 1, 2) | instr(t, 'a')
        printf('%d', n) | group_concat(t, ',') | total(n) | iif(n > 1, 1, 0) | ifnull(n, 0) | typeof(n) | quote(t) | hex(t)
        json_extract(j, '$.a') | json_array_length(j) | json_group_array(n) | json_each(j) | json_type(j) | json_valid(j)
        row_number() OVER (ORDER BY n) | bm25(f) | snippet(f, 0, '[', ']', '...', 8) | highlight(f, 0, '[', ']') | char(65) | "upper"(t)
    """,
    "duckdb": """
        strftime(d, '%Y') | strptime(t, '%Y') | date_trunc('month', d) | date_diff('day', d, e) | epoch(d) | dayname(d) | time_bucket(INTERVAL 1 DAY, d)
        regexp_extract(t, 'a') | string_split(t, ',') | list_aggregate(a, 'sum') | list_transform(a, x -> x + 1) | list_contains(a, 1)
        struct_pack(a := 1) | {'a': n} | unnest(a) | json_extract_string(j, '$.a') | arg_max(n, m) | quantile_cont(n, 0.5) | median(n)
        approx_count_distinct(n) | histogram(n) | map_keys(m) | string_agg(t, ',') | mode(n) | t.upper() | range(3) | any_value(n)
    """,
    "tsql": """
        datediff(day, d, e) | dateadd(day, 1, d) | eomonth(d) | format(d, 'yyyy') | getdate() | isnull(n, 0) | charindex('a', t) | len(t)
        patindex('%a%', t) | stuff(t, 1, 1, 'b') | string_agg(t, ',') | iif(n > 1, 1, 0) | try_cast(t AS INT) | json_value(j, '$.a') | datename(month, d)
    """,
    "oracle": "nvl(n, 0) | to_char(d, 'YYYY') | to_date(t, 'YYYY') | add_months(d, 1) | months_between(d, e) | listagg(t, ',') WITHIN GROUP (ORDER BY t) | trunc(d) | nvl2(n, 1, 0) | regexp_substr(t, 'a') | json_value(j, '$.a')",
    "snowflake": "dateadd(day, 1, d) | iff(n > 1, 1, 0) | to_varchar(n) | parse_json(t) | array_agg(n) | listagg(t, ',') | zeroifnull(n) | div0(n, m) | try_to_number(t) | object_construct('a', n)",
    "bigquery": "date_trunc(d, MONTH) | safe_divide(n, m) | safe.parse_date('%Y', t) | net.host(t) | countif(n > 1) | approx_quantiles(n, 4) | format_date('%Y', d) | json_value(j, '$.a') | array_length(a) | generate_array(1, 3)",
    "trino": "date_diff('day', d, e) | approx_distinct(n) | json_extract_scalar(j, '$.a') | element_at(a, 1) | split_part(t, '-', 1) | from_unixtime(n) | array_join(a, ',') | max_by(n, m)",
    "clickhouse": "toStartOfMonth(d) | countIf(n > 1) | uniqExact(n) | toYYYYMM(d) | arrayJoin(a) | JSONExtractString(j, 'a') | formatDateTime(d, '%Y') | quantile(0.5)(n)",
    "databricks": "date_format(d, 'yyyy') | collect_list(n) | get_json_object(j, '$.a') | explode(a) | nvl(n, 0) | percentile_approx(n, 0.5) | to_date(t)",
}
CALLS = [(d, call.strip()) for d, text in COMMON.items() for line in text.strip().splitlines() for call in line.split(" | ") if call.strip()]


@pytest.mark.parametrize(("dialect", "sql"), REFUSED)
def test_every_measured_bypass_is_refused(dialect, sql):
    with pytest.raises(SqlGuardError):
        guard_sources(guard_readonly(sql, dialect), [])


def test_the_measured_list_is_complete():
    assert len(REFUSED) == 22


@pytest.mark.parametrize(("dialect", "call"), CALLS)
def test_common_read_functions_keep_working(dialect, call):
    guard_readonly(f"SELECT {call} FROM t", dialect)


def test_an_unknown_function_names_the_setting_and_the_setting_opens_it(monkeypatch, caplog):
    sql = "SELECT app.net_price(amount) FROM t"
    with caplog.at_level(logging.INFO), pytest.raises(SqlGuardError, match="AUTO_ONTOLOGY_ALLOWED_FUNCTIONS=app.net_price"):
        guard_readonly(sql, "postgres")
    assert "refused function app.net_price" in caplog.text
    for value in ("other, App.Net_Price", "net_price"):
        monkeypatch.setenv("AUTO_ONTOLOGY_ALLOWED_FUNCTIONS", value)
        guard_readonly(sql, "postgres")
    monkeypatch.setenv("AUTO_ONTOLOGY_ALLOWED_FUNCTIONS", "app.net_price")
    with pytest.raises(SqlGuardError):  # opened in one schema only
        guard_readonly("SELECT evil.net_price(amount) FROM t", "postgres")


def test_a_schema_cannot_borrow_the_name_of_a_built_in_function():
    with pytest.raises(SqlGuardError, match="app.lower"):
        guard_readonly("SELECT app.lower(name) FROM t", "postgres")


@pytest.mark.parametrize(("dialect", "name"), [
    ("postgres", "query_to_xml"), ("postgres", "pg_read_file"), ("postgres", "current_setting"), ("postgres", "ts_stat"),
    ("postgres", "crosstab"), ("mysql", "load_file"), ("mysql", "get_lock"), ("duckdb", "getenv"), ("sqlite", "load_extension"), ("duckdb", "st_read"),
])
def test_the_setting_never_opens_a_dangerous_function(monkeypatch, dialect, name):
    monkeypatch.setenv("AUTO_ONTOLOGY_ALLOWED_FUNCTIONS", f"{name},public.{name}")
    for call in (name, f'"{name}"' if dialect != "mysql" else f"`{name}`"):
        with pytest.raises(SqlGuardError):
            guard_readonly(f"SELECT {call}('x')", dialect)


@pytest.mark.parametrize(("dialect", "sql"), [
    ("mysql", "SELECT @@global.datadir"), ("mysql", "SELECT @x := @x + 1 FROM t"), ("tsql", "SELECT @@VERSION"),
    ("tsql", "SELECT NEXT VALUE FOR seq"), ("postgres", "SELECT table_to_xmlschema('t', true, true, '')"),
    ("postgres", "SELECT query_to_xml_and_xmlschema('select 1', true, true, '')"),
    ("postgres", "SELECT lower(query_to_xml('select 1', true, true, '')::text)"),
    ("postgres", "SELECT 1 FROM t WHERE pg_catalog.current_setting('x') = 'y'"),
])
def test_variables_sequences_and_nested_calls_are_refused(dialect, sql):
    with pytest.raises(SqlGuardError):
        guard_readonly(sql, dialect)


def test_run_sql_refuses_and_runs(modeled):
    with pytest.raises(OntologyError, match="AUTO_ONTOLOGY_ALLOWED_FUNCTIONS"):
        modeled.run_sql("SELECT my_udf(status) FROM orders")
    ran = modeled.run_sql("SELECT strftime('%Y', order_date) AS y, json_group_array(status) FROM orders GROUP BY 1 ORDER BY 1")
    assert [r[0] for r in ran["rows"]] == ["2023", "2024"]


def test_full_text_search_over_the_knowledge_store_still_runs(svc):
    svc.knowledge.save_concept("Fan-out", description="Rows repeated by a one-to-many join.", body="Aggregate before joining.")
    ran = svc.run_sql(
        "SELECT name, bm25(terms_fts) AS score, snippet(terms_fts, 0, '[', ']', '...', 8) FROM terms_fts "
        "WHERE terms_fts MATCH '\"joining\"*' ORDER BY bm25(terms_fts)", datasource="knowledge",
    )
    assert ran["row_count"] == 1
