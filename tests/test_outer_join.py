"""A WHERE condition on the null side of an outer join turns it into an inner one."""

from __future__ import annotations

import pytest
from sqlglot import parse_one

from auto_ontology_mcp import structure


def _filters(sql: str) -> list[str]:
    return structure.outer_join_filters(parse_one(sql))


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        # the null-extended side is tested: unmatched rows go
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x = 1", True),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x IN (1, 2)", True),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE LOWER(b.x) LIKE 'a%'", True),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE NOT (b.x = 1)", True),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x = a.x", True),
        # the other side, the ON clause, the anti-join idiom and NULL-tolerant wrappers are fine
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE a.x = 1", False),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id AND b.x = 1", False),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x IS NULL", False),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x IS NOT NULL", False),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE COALESCE(b.x, '') = ''", False),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x = 1 OR a.x = 2", False),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x = 1 OR b.x = 2", True),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE IF(b.x = 1, 1, 0) = 0", False),
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE IIF(b.x = 1, 1, 0) = 0", False),
        # no outer join, no warning
        ("SELECT * FROM a JOIN b ON a.id = b.a_id WHERE b.x = 1", False),
        ("SELECT * FROM a, b WHERE a.id = b.a_id AND b.x = 1", False),
        # RIGHT and FULL reject the other side
        ("SELECT * FROM a RIGHT JOIN b ON a.id = b.a_id WHERE a.x = 1", True),
        ("SELECT * FROM a RIGHT JOIN b ON a.id = b.a_id WHERE b.x = 1", False),
        ("SELECT * FROM a FULL JOIN b ON a.id = b.a_id WHERE b.x > 1", True),
        # a correlated subquery of its own is left out
        ("SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE EXISTS (SELECT 1 FROM c WHERE c.id = b.id)", False),
    ],
)
def test_the_outer_join_filters_it_reports(sql: str, expected: bool):
    assert bool(_filters(sql)) is expected


def test_a_warning_names_the_table_and_its_alias():
    out = _filters(
        "SELECT * FROM customers c LEFT JOIN orders o ON o.customer_id = c.customer_id "
        "WHERE o.status = 'Delivered'"
    )

    assert out and "orders AS o" in out[0]
    assert "o.status = 'Delivered'" in out[0]
    assert "inner" in out[0]


def test_each_outer_join_is_reported():
    out = _filters(
        "SELECT * FROM a LEFT JOIN b ON a.id = b.a_id LEFT JOIN c ON a.id = c.a_id "
        "WHERE b.x = 1 AND c.y = 2"
    )

    assert len(out) == 2


def test_an_outer_scope_does_not_silence_the_inner_one():
    out = structure.outer_join_filters(parse_one(
        "SELECT * FROM x WHERE x.k = 1 OR EXISTS "
        "(SELECT 1 FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x = 1)"
    ))

    assert out


def test_one_join_with_two_conditions_gets_one_warning():
    out = structure.outer_join_filters(parse_one(
        "SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x = 1 AND b.y = 2"
    ))

    assert len(out) == 1
    assert "b.x = 1" in out[0] and "b.y = 2" in out[0]


def test_a_full_join_names_only_the_tested_side():
    out = structure.outer_join_filters(parse_one("SELECT * FROM a FULL JOIN b ON a.id = b.a_id WHERE a.x = 1"))

    assert "tests a from an outer join" in out[0]
    assert "(a NULL)" in out[0] and "b NULL" not in out[0]


def test_an_inner_scope_is_checked_too():
    out = _filters(
        "SELECT * FROM (SELECT * FROM a LEFT JOIN b ON a.id = b.a_id WHERE b.x = 1) t"
    )

    assert out


def test_validate_sql_reports_the_null_side_filter(svc):
    out = svc.validate_sql(
        "SELECT c.customer_name, COUNT(*) AS n FROM customers c LEFT JOIN orders o "
        "ON o.customer_id = c.customer_id WHERE o.status = 'Delivered' GROUP BY 1"
    )

    assert out["valid"]
    assert any("outer join" in warning and "inner" in warning for warning in out["warnings"])


def test_validate_sql_leaves_the_anti_join_and_the_on_clause_alone(svc):
    sqls = (
        "SELECT c.customer_name FROM customers c LEFT JOIN orders o "
        "ON o.customer_id = c.customer_id WHERE o.order_id IS NULL",
        "SELECT c.customer_name, COUNT(o.order_id) AS n FROM customers c LEFT JOIN orders o "
        "ON o.customer_id = c.customer_id AND o.status = 'Delivered' GROUP BY 1",
    )
    for sql in sqls:
        out = svc.validate_sql(sql)
        assert out["valid"], out["errors"]
        assert not any("outer join" in warning for warning in out["warnings"]), out["warnings"]


def test_a_comma_in_from_does_not_shift_the_join_side():
    warned = structure.outer_join_filters(
        parse_one("SELECT * FROM a, b LEFT JOIN c ON b.id = c.b_id WHERE c.x = 1")
    )
    quiet = structure.outer_join_filters(
        parse_one("SELECT * FROM a, b LEFT JOIN c ON b.id = c.b_id WHERE a.x = 1")
    )

    assert warned and "c.x = 1" in warned[0]
    assert quiet == []
