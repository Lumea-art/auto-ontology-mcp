"""validate_sql catches SQL that loses rows to NULL without an error (AOM-199).

Three patterns, judged from the stored profile and declared keys, with no probe:
NOT IN (subquery) over a column holding NULLs, a WHERE condition on the optional side of a
LEFT JOIN, and a negative filter (<>, NOT IN, NOT LIKE) on a column with NULLs.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from pathlib import Path

import pytest

from auto_ontology_mcp.service import OntologyService

NULLISH = re.compile(r"NULL|optional side|inner join", re.IGNORECASE)


@pytest.fixture()
def shop(settings, tmp_path) -> tuple[OntologyService, Path]:
    db = tmp_path / "nulls.sqlite"
    with sqlite3.connect(db) as con:
        con.executescript(
            """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, region TEXT);
            CREATE TABLE employees (id INTEGER PRIMARY KEY, name TEXT NOT NULL, manager_id INTEGER REFERENCES employees(id),
                                    mentor_id INTEGER);
            CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
                                 status TEXT NOT NULL, cancel_reason TEXT, amount REAL NOT NULL);
            """
        )
        con.executemany(
            "INSERT INTO customers VALUES (?, ?, ?)", [(1, "Ann", "EU"), (2, "Bo", "US"), (3, "Cy", None), (4, "Di", "EU")]
        )
        # The CEO has no manager: one NULL in manager_id (25%). mentor_id holds no NULL but is declared nullable.
        con.executemany("INSERT INTO employees VALUES (?, ?, ?, ?)", [(1, "Ceo", None, 2), (2, "Vp", 1, 1), (3, "Dev", 2, 2), (4, "Ops", 2, 2)])
        # Customer 4 (Di) has no orders. 8 of 11 orders have no cancel_reason (73%).
        con.executemany(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
            [
                (i, 1 + i % 3, "cancelled" if i % 3 == 0 else "shipped", None if i % 3 else ("late" if i % 2 else "damaged"), 10.0 * i)
                for i in range(1, 12)
            ],
        )
    con.close()
    svc = OntologyService(settings)
    svc.add_datasource("shop", f"sqlite:///{db}", description="orders")
    return svc, db


def _rows(db: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(db) as con:
        rows = con.execute(sql).fetchall()
    con.close()
    return rows


def _check(svc: OntologyService, sql: str) -> dict:
    return svc.validate_sql(sql, "shop")


# ------------------------------------------------------------- 1. NOT IN (subquery)
NOT_IN = "SELECT name FROM employees WHERE id NOT IN (SELECT manager_id FROM employees) ORDER BY id"


def test_not_in_over_a_column_holding_nulls_is_an_error_and_not_exists_is_the_fix(shop, caplog):
    svc, db = shop
    caplog.set_level(logging.DEBUG, logger="auto_ontology_mcp.structure")
    result = _check(svc, NOT_IN)
    assert not result["valid"] and result["warnings"] == []
    (error,) = result["errors"]
    assert "employees.manager_id" in error and "25%" in error and "returns no rows" in error
    assert "IS NOT NULL" in error
    # The claim holds: the query really returns nothing, although Dev and Ops manage no one.
    assert _rows(db, NOT_IN) == []
    rewrite = re.search(r"NOT EXISTS \(SELECT 1 FROM employees AS s WHERE s\.manager_id = employees\.id\)", error)
    assert rewrite, error
    assert _rows(db, f"SELECT name FROM employees WHERE {rewrite.group(0)} ORDER BY id") == [("Dev",), ("Ops",)]
    assert "null semantics: NOT IN over a column holding NULLs" in caplog.text


def test_not_in_over_a_declared_nullable_column_never_profiled_is_a_warning(shop):
    svc, _ = shop
    with svc.store.tx() as con:
        con.execute("UPDATE catalog_column SET null_fraction = NULL WHERE name = 'manager_id'")
    result = _check(svc, NOT_IN)
    assert result["errors"] == []
    (warning,) = result["warnings"]
    assert "employees.manager_id is declared nullable" in warning and "NOT EXISTS" in warning


def test_a_null_literal_in_a_not_in_list_is_an_error(shop):
    svc, db = shop
    sql = "SELECT name FROM employees WHERE id NOT IN (1, NULL)"
    (error,) = _check(svc, sql)["errors"]
    assert "lists NULL" in error and "returns no rows" in error
    assert _rows(db, sql) == []


def test_a_cte_that_renames_the_nullable_column_is_traced(shop):
    svc, db = shop
    sql = "WITH bosses AS (SELECT manager_id AS boss FROM employees) SELECT name FROM employees WHERE id NOT IN (SELECT boss FROM bosses)"
    (error,) = _check(svc, sql)["errors"]
    assert "25% of employees.manager_id is NULL" in error
    assert _rows(db, sql) == []
    rewrite = re.search(r"NOT EXISTS \(SELECT 1 FROM bosses AS s WHERE s\.boss = employees\.id\)", error)
    assert rewrite, error
    cte = "WITH bosses AS (SELECT manager_id AS boss FROM employees) "
    assert _rows(db, f"{cte}SELECT name FROM employees WHERE {rewrite.group(0)} ORDER BY id") == [("Dev",), ("Ops",)]


# ------------------------------------------------------- 2. LEFT JOIN turned inner
LEFT = "SELECT c.name, o.id FROM customers c LEFT JOIN orders o ON o.customer_id = c.id"


@pytest.mark.parametrize(
    "where",
    ["o.status = 'shipped'", "o.amount > 20", "o.status IN ('shipped')", "o.status LIKE 'ship%'", "o.status <> 'cancelled'"],
)
def test_a_where_condition_on_the_optional_side_turns_the_left_join_inner(shop, where):
    svc, db = shop
    sql = f"{LEFT} WHERE {where}"
    warnings = _check(svc, sql)["warnings"]
    joins = [w for w in warnings if "right side of an outer join" in w]
    assert len(joins) == 1, warnings
    assert "orders AS o" in joins[0] and "into ON" in joins[0] and "INNER" in joins[0]
    # Di has no orders, and the WHERE drops her row that the LEFT JOIN kept.
    assert "Di" not in {name for name, _ in _rows(db, sql)}
    assert "Di" in {name for name, _ in _rows(db, LEFT)}


def test_a_right_join_judges_the_left_side(shop):
    svc, _ = shop
    sql = "SELECT c.name FROM orders o RIGHT JOIN customers c ON o.customer_id = c.id WHERE o.status = 'shipped'"
    (warning,) = _check(svc, sql)["warnings"]
    assert "orders AS o from the left side of an outer join" in warning


# --------------------------------------------------------- 3. negative filters
@pytest.mark.parametrize(
    "where",
    ["cancel_reason <> 'late'", "cancel_reason != 'late'", "cancel_reason NOT IN ('late', 'damaged')", "cancel_reason NOT LIKE 'lat%'"],
)
def test_a_negative_filter_on_a_column_with_nulls_states_the_share(shop, where):
    svc, db = shop
    sql = f"SELECT COUNT(*) FROM orders WHERE {where}"
    (warning,) = _check(svc, sql)["warnings"]
    assert "73% of orders.cancel_reason is NULL and those rows are excluded" in warning
    assert "OR orders.cancel_reason IS NULL" in warning and "COALESCE" in warning
    # The 8 orders with no reason are not counted, and the suggested form counts them.
    fixed = re.search(r"write \((.+?) OR orders\.cancel_reason IS NULL\)", warning).group(1)
    assert _rows(db, sql)[0][0] + 8 == _rows(db, f"SELECT COUNT(*) FROM orders WHERE ({fixed} OR orders.cancel_reason IS NULL)")[0][0]


def test_a_cte_that_renames_the_column_keeps_the_share(shop):
    svc, _ = shop
    sql = "WITH r AS (SELECT cancel_reason AS reason FROM orders) SELECT COUNT(*) FROM r WHERE reason <> 'late'"
    (warning,) = _check(svc, sql)["warnings"]
    assert "73% of orders.cancel_reason is NULL" in warning and "r.reason IS NULL" in warning


# ------------------------------------------------- counterexamples stay silent
@pytest.mark.parametrize(
    "sql",
    [
        # NOT IN over a primary key, a NOT NULL column, or a column profiled with no NULL
        "SELECT name FROM customers WHERE id NOT IN (SELECT id FROM employees)",
        "SELECT name FROM customers WHERE id NOT IN (SELECT customer_id FROM orders)",
        "SELECT name FROM employees WHERE id NOT IN (SELECT mentor_id FROM employees)",
        # the subquery filters the NULLs out, or a NOT EXISTS is used
        "SELECT name FROM employees WHERE id NOT IN (SELECT manager_id FROM employees WHERE manager_id IS NOT NULL)",
        "SELECT name FROM employees e WHERE NOT EXISTS (SELECT 1 FROM employees s WHERE s.manager_id = e.id)",
        "SELECT name FROM employees WHERE id NOT IN (1, 2)",
        # anti-join, condition in ON, OR ... IS NULL, COALESCE
        "SELECT c.name FROM customers c LEFT JOIN orders o ON o.customer_id = c.id WHERE o.id IS NULL",
        "SELECT c.name FROM customers c LEFT JOIN orders o ON o.customer_id = c.id AND o.status = 'shipped'",
        "SELECT c.name FROM customers c LEFT JOIN orders o ON o.customer_id = c.id WHERE o.status = 'shipped' OR o.id IS NULL",
        "SELECT c.name FROM customers c LEFT JOIN orders o ON o.customer_id = c.id WHERE COALESCE(o.amount, 0) > 0",
        "SELECT c.name FROM customers c LEFT JOIN orders o ON o.customer_id = c.id WHERE c.region = 'EU' AND o.id IS NOT NULL",
        # the same WHERE on an inner join
        "SELECT c.name FROM customers c JOIN orders o ON o.customer_id = c.id WHERE o.status = 'shipped'",
        # <> on a column with no NULL, or on one the query tests for NULL itself
        "SELECT COUNT(*) FROM orders WHERE status <> 'shipped'",
        "SELECT COUNT(*) FROM orders WHERE cancel_reason <> 'late' AND cancel_reason IS NOT NULL",
        "SELECT COUNT(*) FROM orders WHERE (cancel_reason <> 'late' OR cancel_reason IS NULL)",
        # NOT IN in the select list drops no row
        "SELECT name, id NOT IN (SELECT manager_id FROM employees) AS leaf FROM employees",
    ],
)
def test_counterexamples_raise_nothing(shop, sql):
    result = _check(shop[0], sql)
    assert result["errors"] == [] and result["warnings"] == [], result


def test_a_negative_filter_on_a_never_profiled_column_is_silent(shop):
    svc, _ = shop
    with svc.store.tx() as con:
        con.execute("UPDATE catalog_column SET null_fraction = NULL WHERE name = 'cancel_reason'")
    result = _check(svc, "SELECT COUNT(*) FROM orders WHERE cancel_reason <> 'late'")
    assert not [w for w in result["warnings"] if NULLISH.search(w)]


# ------------------------------------------------- counterexamples of AOM-199 (issue #200)
def test_parenthesized_not_in_subquery_returns_no_rows_and_must_error(shop):
    svc, db = shop
    sql = "SELECT name FROM employees WHERE NOT (id IN (SELECT manager_id FROM employees))"
    assert _rows(db, sql) == []
    (error,) = [e for e in _check(svc, sql)["errors"] if NULLISH.search(e)]
    assert "NOT EXISTS" in error


def test_not_in_subquery_with_negated_and_still_returns_null_and_must_error(shop):
    svc, db = shop
    sql = "SELECT name FROM employees WHERE id NOT IN (SELECT manager_id FROM employees WHERE NOT (manager_id = 1 AND name = 'Vp'))"
    assert _rows(db, sql) == []
    assert [e for e in _check(svc, sql)["errors"] if NULLISH.search(e)]


def test_negative_filter_not_silenced_by_is_null_in_select_list(shop):
    svc, _ = shop
    sql = "SELECT id, cancel_reason IS NULL AS open FROM orders WHERE cancel_reason <> 'late'"
    (warning,) = [w for w in _check(svc, sql)["warnings"] if NULLISH.search(w)]
    assert "73% of orders.cancel_reason is NULL" in warning
