"""A composite foreign key is one join: every column pair in the hint, and a partial join is reported."""

from __future__ import annotations

import sqlite3

from auto_ontology_mcp.service import OntologyService

DDL = """
CREATE TABLE pairs (x INTEGER, y INTEGER, PRIMARY KEY (x, y));
CREATE TABLE lines (line_id INTEGER PRIMARY KEY, a INTEGER, b INTEGER,
    FOREIGN KEY (a, b) REFERENCES pairs(x, y));
CREATE TABLE parents (id INTEGER PRIMARY KEY);
CREATE TABLE children (id INTEGER PRIMARY KEY, p INTEGER REFERENCES parents(id));
INSERT INTO pairs VALUES (1, 10), (2, 20);
INSERT INTO lines VALUES (1, 1, 10), (2, 2, 20);
INSERT INTO parents VALUES (1);
INSERT INTO children VALUES (1, 1);
"""


def _scan(settings, tmp_path):
    path = tmp_path / "composite.sqlite"
    con = sqlite3.connect(path)
    con.executescript(DDL)
    con.commit()
    con.close()
    svc = OntologyService(settings)
    svc.add_datasource("c", f"sqlite:///{path}")
    return svc


def _rels(svc):
    return {r["source"]: r for r in svc.list_relationships(status="all")["relationships"]}


def test_declared_composite_key_marks_both_pairs_as_one_constraint(settings, tmp_path):
    rels = _rels(_scan(settings, tmp_path))

    key = rels["lines.a"]["constraint"]
    assert key == rels["lines.b"]["constraint"]
    assert "lines(a, b)" in key and "pairs(x, y)" in key
    assert "constraint" not in rels["children.p"]


def test_join_path_emits_every_column_of_the_key(settings, tmp_path):
    svc = _scan(settings, tmp_path)

    hops = svc.find_join_path("lines", "pairs")["hops"]
    assert [h["on"] for h in hops] == ["lines.a = pairs.x AND lines.b = pairs.y"]

    single = svc.find_join_path("children", "parents")["hops"]
    assert [h["on"] for h in single] == ["children.p = parents.id"]


def test_a_partial_composite_join_is_reported(settings, tmp_path):
    svc = _scan(settings, tmp_path)

    complete = "SELECT * FROM lines l JOIN pairs p ON l.a = p.x AND l.b = p.y"
    assert not any("composite" in w for w in svc.validate_sql(complete)["warnings"])

    partial = "SELECT * FROM lines l JOIN pairs p ON l.a = p.x"
    warnings = [w for w in svc.validate_sql(partial)["warnings"] if "composite" in w]
    assert warnings and "lines.b = pairs.y" in warnings[0]

def test_two_composite_keys_on_the_same_columns_stay_two_joins(settings, tmp_path):
    path = tmp_path / "two_targets.sqlite"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE pairs (x INTEGER, y INTEGER, PRIMARY KEY (x, y));
        CREATE TABLE pairs_archive (x INTEGER, y INTEGER, PRIMARY KEY (x, y));
        CREATE TABLE lines (line_id INTEGER PRIMARY KEY, a INTEGER, b INTEGER,
            FOREIGN KEY (a, b) REFERENCES pairs(x, y),
            FOREIGN KEY (a, b) REFERENCES pairs_archive(x, y));
        INSERT INTO pairs VALUES (1, 10);
        INSERT INTO pairs_archive VALUES (1, 10);
        INSERT INTO lines VALUES (1, 1, 10);
    """)
    con.commit()
    con.close()
    svc = OntologyService(settings)
    svc.add_datasource("two", f"sqlite:///{path}")

    constraints = {
        r["constraint"] for r in svc.list_relationships(status="all")["relationships"]
        if r["source"].startswith("lines")
    }
    assert len(constraints) == 2

    assert [h["on"] for h in svc.find_join_path("lines", "pairs")["hops"]] == [
        "lines.a = pairs.x AND lines.b = pairs.y"
    ]
    assert [h["on"] for h in svc.find_join_path("lines", "pairs_archive")["hops"]] == [
        "lines.a = pairs_archive.x AND lines.b = pairs_archive.y"
    ]

    partial = "SELECT * FROM lines l JOIN pairs_archive p ON l.a = p.x"
    warnings = [w for w in svc.validate_sql(partial)["warnings"] if "composite" in w]
    assert warnings and "lines.b = pairs_archive.y" in warnings[0]
