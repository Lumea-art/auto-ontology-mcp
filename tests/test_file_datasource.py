"""CSV, TSV, JSON, JSONL and XLSX files as a datasource: values, reports, refresh and access rules."""

from __future__ import annotations

import json
import logging
import os
import socket
import sqlite3
import sys
import threading
import time
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from auto_ontology_mcp import files
from auto_ontology_mcp.service import OntologyError, OntologyService

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


@pytest.fixture()
def data(tmp_path) -> Path:
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


@pytest.fixture()
def svc(settings, tmp_path) -> OntologyService:
    return OntologyService(replace(settings, home=tmp_path / "home", store_path=tmp_path / "home" / "ontology.db", semantic_search=False))


def _add(svc, source, name="f") -> dict[str, dict]:
    return {t["table"]: t for t in svc.add_datasource(name, str(source))["files"]["tables"]}


def _rows(svc, sql, name="f") -> list[list]:
    return svc.run_sql(sql, datasource=name)["rows"]


def _types(svc, table, name="f") -> dict[str, str]:
    return {c["column"]: c["type"] for c in svc.describe_table(table, datasource=name)["columns"]}


def write_xlsx(path: Path, sheets: dict[str, str], *, strings=(), formats=(), hidden=(), prolog="", date1904=False, extra=None) -> Path:
    """A minimal workbook; *sheets* maps a title to its <row> elements, *formats* lists custom format codes (style 1, 2, ...)."""
    rels = "".join(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1))
    listed = "".join(
        f'<sheet name="{title}" sheetId="{i}" r:id="rId{i}"{" state=\"hidden\"" if title in hidden else ""}/>' for i, title in enumerate(sheets, 1)
    )
    parts = {
        "_rels/.rels": f'<Relationships xmlns="x"><Relationship Id="a" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook {NS} xmlns:r="{REL}"><workbookPr date1904="{int(date1904)}"/><sheets>{listed}</sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="x">{rels}<Relationship Id="s" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>'
        f'<Relationship Id="y" Type="{REL}/styles" Target="styles.xml"/></Relationships>',
        "xl/sharedStrings.xml": f'{prolog}<sst {NS}>{"".join(strings)}</sst>',
        "xl/styles.xml": f'<styleSheet {NS}><numFmts>{"".join(f"<numFmt numFmtId=\"{164 + i}\" formatCode=\"{c}\"/>" for i, c in enumerate(formats))}</numFmts>'
        f'<cellXfs><xf numFmtId="0"/>{"".join(f"<xf numFmtId=\"{164 + i}\"/>" for i in range(len(formats)))}</cellXfs></styleSheet>',
        **{f"xl/worksheets/sheet{i}.xml": f"<worksheet {NS}><sheetData>{rows}</sheetData></worksheet>" for i, rows in enumerate(sheets.values(), 1)},
        **(extra or {}),
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in parts.items():
            z.writestr(name, content)
    return path


def text_row(*cells) -> str:
    return "<row>" + "".join(f'<c t="inlineStr"><is><t>{c}</t></is></c>' for c in cells) + "</row>"


# ------------------------------------------------------------------ values
def test_csv_values_are_not_changed(svc, data):
    (data / "members.csv").write_text(
        "id,zip,account,joined,score,ratio,version\n"
        "1,00123,1234567890123456,2024-01-05,10,0.5,12E5\n2,04567,9999999999999999,2024-02-10,,1.25,3E1\n", encoding="utf-8")
    table = _add(svc, data / "members.csv")["members"]
    assert (table["rows"], table["columns"], table["encoding"]) == (2, 7, "utf-8")
    assert "changed" not in table
    assert _types(svc, "members") == {
        "id": "INTEGER", "zip": "TEXT", "account": "TEXT", "joined": "TEXT", "score": "INTEGER", "ratio": "REAL", "version": "TEXT"}
    assert _rows(svc, "SELECT * FROM members ORDER BY id") == [
        [1, "00123", "1234567890123456", "2024-01-05", 10, 0.5, "12E5"], [2, "04567", "9999999999999999", "2024-02-10", None, 1.25, "3E1"]]


def test_one_word_keeps_a_column_text_and_the_report_says_so(svc, data):
    (data / "t.csv").write_text("id,amount\n" + "".join(f"{i},{i}.50\n" for i in range(1, 30)) + "30,n/a\n", encoding="utf-8")
    table = _add(svc, data / "t.csv")["t"]
    assert _types(svc, "t")["amount"] == "TEXT"
    assert table["mostly_numeric_columns"] == ["amount: text, because 1 of 30 values are not plain numbers"]
    assert _rows(svc, "SELECT amount FROM t WHERE id = 1") == [["1.50"]]


@pytest.mark.parametrize(("encoding", "reported"), [("utf-8", "utf-8"), ("utf-8-sig", "utf-8"), ("cp949", "cp949"), ("utf-16", "utf-16")])
@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
def test_encodings_and_delimiters(svc, data, encoding, reported, delimiter):
    rows = [["상품", "메모"], ["사과", '"맛, 있다; 정말"'], ["배", "좋다"]]
    (data / "재고.csv").write_bytes("\r\n".join(delimiter.join(r) for r in rows).encode(encoding))
    assert _add(svc, data / "재고.csv")["재고"]["encoding"] == reported
    assert _rows(svc, 'SELECT "상품", "메모" FROM "재고"') == [["사과", "맛, 있다; 정말"], ["배", "좋다"]]


def test_tsv_and_decimal_commas(svc, data):
    (data / "a.tsv").write_text("x\ty\n1\ta,b\n", encoding="utf-8")
    (data / "b.csv").write_text("x;y\n1,5;2,5\n3,5;4,5\n", encoding="utf-8")
    _add(svc, data)
    assert _rows(svc, "SELECT y FROM a") == [["a,b"]]
    assert _rows(svc, "SELECT x, y FROM b") == [["1,5", "2,5"], ["3,5", "4,5"]]


def test_messy_headers_and_rows_are_repaired_and_counted(svc, data):
    (data / "m.csv").write_text('id,Name,name,,"two\nlines"\n1,a,b,c,d\n2,short\n\n3,a,b,c,d,extra\n4, ,b,c,d\n', encoding="utf-8")
    table = _add(svc, data / "m.csv")["m"]
    assert table["changed"] == {
        "blank_rows_skipped": 1, "duplicate_headers_renamed": 1, "empty_headers_named": 2, "rows_longer_than_header": 1,
        "rows_shorter_than_header": 1, "whitespace_cells_to_null": 1}
    ran = svc.run_sql("SELECT * FROM m ORDER BY id", datasource="f")
    assert ran["columns"] == ["id", "Name", "name_2", "column_4", "two lines", "column_6"]
    assert ran["rows"] == [[1, "a", "b", "c", "d", None], [2, "short", None, None, None, None],
                           [3, "a", "b", "c", "d", "extra"], [4, None, "b", "c", "d", None]]


def test_json_keeps_types_and_nested_values(svc, data):
    (data / "j.json").write_text(
        '[{"id": 1, "code": "007", "ok": true, "price": 1.10, "tags": ["a", 1.10], "big": 12345678901234567890}, {"id": 2, "new": null, "price": 3}]',
        encoding="utf-8")
    (data / "l.jsonl").write_text('{"id": 1, "digits": "12"}\n\n{"id": 2, "digits": "34"}\n', encoding="utf-8")
    tables = _add(svc, data)
    assert tables["j"]["changed"] == {"nested_values_kept_as_json_text": 1}
    assert _rows(svc, "SELECT * FROM j ORDER BY id") == [
        [1, "007", 1, 1.1, '["a", 1.10]', "12345678901234567890", None], [2, None, None, 3.0, None, None, None]]
    assert _types(svc, "l") == {"id": "INTEGER", "digits": "TEXT"}


def test_xlsx_sheets_dates_padding_and_errors(svc, data):
    strings = ["<si><t>name</t></si>", "<si><r><t>Se</t></r><r><t>oul</t></r><rPh><t>phonetic</t></rPh></si>"]
    orders = (
        "<row r=\"1\"><c r=\"A1\" t=\"inlineStr\"><is><t>Report 2024</t></is></c></row>"
        '<row r="3"><c r="A3" t="inlineStr"><is><t>id</t></is></c><c r="B3" t="s"><v>0</v></c><c r="C3" t="inlineStr"><is><t>day</t></is></c>'
        '<c r="D3" t="inlineStr"><is><t>zip</t></is></c><c r="E3" t="inlineStr"><is><t>at</t></is></c><c r="F3" t="inlineStr"><is><t>rate</t></is></c></row>'
        '<row r="4"><c r="A4"><v>1</v></c><c r="B4" t="s"><v>1</v></c><c r="C4" s="1"><v>45292</v></c><c r="D4" s="2"><v>123</v></c>'
        '<c r="E4" s="3"><v>45292.75</v></c><c r="F4"><v>1.5E-3</v></c></row>'
        '<row r="5"><c r="A5"><v>2</v></c><c r="D5" s="2"><v>4567</v></c><c r="F5" t="e"><v>#N/A</v></c></row>'
    )
    write_xlsx(data / "book.xlsx", {"Orders": orders, "Sheet2": text_row("a", "b") + text_row("1", "2"), "Secret": text_row("x"), "Empty": ""},
               strings=strings, formats=("yyyy-mm-dd", "00000", "yyyy/m/d h:mm"), hidden=("Secret",))
    result = svc.add_datasource("f", str(data / "book.xlsx"))["files"]
    assert {t["table"] for t in result["tables"]} == {"Orders", "book_Sheet2"}
    assert {s["file"]: s["reason"] for s in result["skipped"]} == {
        "book.xlsx › Secret": "hidden sheet", "book.xlsx › Empty": "no rows or no header"}
    assert result["tables"][0]["changed"] == {"error_cells_to_null": 1, "title_rows_skipped": 1}
    assert _rows(svc, "SELECT * FROM Orders ORDER BY id") == [
        [1, "Seoul", "2024-01-01", "00123", "2024-01-01 18:00:00", 0.0015], [2, None, None, "04567", None, None]]
    assert _types(svc, "book_Sheet2") == {"a": "TEXT", "b": "TEXT"}  # digits typed as text in the workbook


@pytest.mark.parametrize(("serial", "kind", "epoch", "shown"), [
    ("1", "date", False, "1900-01-01"), ("59", "date", False, "1900-02-28"), ("60", "date", False, None), ("61", "date", False, "1900-03-01"),
    ("45292", "date", False, "2024-01-01"), ("43830", "date", True, "2024-01-01"), ("0.5", "time", False, "12:00:00"),
    ("1.5", "elapsed", False, "36:00:00"), ("-1", "date", False, None),
])
def test_excel_date_numbers(serial, kind, epoch, shown):
    assert files._serial(serial, kind, epoch) == shown


@pytest.mark.parametrize(("code", "meaning"), [
    ("#,##0.00", None), ("General", None), ("0.00E+00", None), ("[Red]0", None), ('0"day"', None), ("yyyy-mm-dd", "date"), ("mmm-yy", "date"),
    ('[$-412]yyyy"년" m"월" d"일"', "date"), ("h:mm", "time"), ("mm:ss.0", "time"), ("[h]:mm", "elapsed"), ("00000", 5), ("@", None),
])
def test_excel_number_formats(code, meaning):
    assert files._number_format(200, code) == meaning


# ------------------------------------------------------------------ like a database
def test_a_folder_is_joined_validated_and_answered_like_a_database(svc, data):
    (data / "customers.csv").write_text("customer_id,name\n" + "".join(f"{i},C{i}\n" for i in range(1, 41)), encoding="utf-8")
    (data / "orders.csv").write_text("order_id,customer_id,amount\n" + "".join(f"{i},{i % 40 + 1},{i}.5\n" for i in range(1, 201)), encoding="utf-8")
    (data / "readme.md").write_text("notes", encoding="utf-8")
    added = svc.add_datasource("f", str(data))
    assert added["files"]["skipped"] == [{"file": "readme.md", "reason": "not a supported format"}]
    joins = {(r["source"], r["target"]) for r in svc.list_relationships("f", status="all")["relationships"]}
    assert ("orders.customer_id", "customers.customer_id") in joins
    ran = svc.run_sql("SELECT SUM(o.amount) FROM orders o JOIN customers c ON c.customer_id = o.customer_id", datasource="f")
    assert ran["rows"] == [[20200.0]]
    assert not svc.validate_sql("SELECT nope FROM orders", datasource="f")["valid"]
    with pytest.raises(OntologyError):
        svc.run_sql("DELETE FROM orders", datasource="f")


def test_the_source_is_only_read_and_the_copy_is_private(svc, data, settings):
    path = data / "t.csv"
    path.write_text("a\n1\n", encoding="utf-8")
    os.chmod(path, 0o400)
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    _add(svc, path)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    assert [p.name for p in data.iterdir()] == ["t.csv"]
    copies = list((svc.settings.home / "files").iterdir())
    assert len(copies) == 1
    if os.name == "posix":
        assert copies[0].stat().st_mode & 0o077 == 0
    assert svc.check_readiness()["datasources"][0]["url"] == f"file://{files._real(path)}"


def test_a_changed_source_warns_until_it_is_scanned_again(svc, data):
    path = data / "t.csv"
    path.write_text("a\n1\n", encoding="utf-8")
    _add(svc, path)
    assert not any("source files" in w for w in svc.run_sql("SELECT a FROM t", datasource="f")["warnings"])
    path.write_text("a,b\n1,x\n2,y\n", encoding="utf-8")
    ran = svc.run_sql("SELECT a FROM t", datasource="f")
    assert ran["rows"] == [[1]] and any("scan_datasource" in w for w in ran["warnings"])
    scanned = svc.scan_datasource("f")
    assert scanned["files"]["tables"][0]["rows"] == 2
    ran = svc.run_sql("SELECT a, b FROM t ORDER BY a", datasource="f")
    assert ran["rows"] == [[1, "x"], [2, "y"]] and not any("source files" in w for w in ran["warnings"])
    path.unlink()
    assert any("no longer be read" in w for w in svc.run_sql("SELECT a FROM t", datasource="f")["warnings"])


def test_a_new_file_in_the_folder_makes_the_copy_stale(svc, data):
    (data / "a.csv").write_text("a\n1\n", encoding="utf-8")
    _add(svc, data)
    (data / "b.csv").write_text("b\n1\n", encoding="utf-8")
    assert any("scan_datasource" in w for w in svc.run_sql("SELECT a FROM a", datasource="f")["warnings"])


@pytest.mark.parametrize("broken", ['a,b\n1,"never closed\n2,3\n', "", "\xff\xfe\xfa"])
def test_a_failed_conversion_keeps_the_previous_copy(svc, data, broken):
    path = data / "t.csv"
    path.write_text("a\n1\n", encoding="utf-8")
    _add(svc, path)
    path.write_bytes(broken.encode("latin-1"))
    with pytest.raises(OntologyError):
        svc.scan_datasource("f")
    assert _rows(svc, "SELECT a FROM t") == [[1]]
    assert len(list((svc.settings.home / "files").iterdir())) == 1  # no temporary file left


def test_registering_a_database_under_the_name_drops_the_copy(svc, data, tmp_path):
    (data / "t.csv").write_text("a\n1\n", encoding="utf-8")
    _add(svc, data / "t.csv")
    db = tmp_path / "x.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE z (q INTEGER)")
    svc.add_datasource("f", f"sqlite:///{db}")
    assert not list((svc.settings.home / "files").iterdir())


# ------------------------------------------------------------------ refusals
def test_unsupported_formats_say_what_to_do(svc, data):
    for name, hint in (("x.parquet", "DuckDB"), ("x.xls", "xlsx"), ("x.db", "sqlite:///"), ("x.pdf", "Supported files")):
        (data / name).write_bytes(b"x")
        with pytest.raises(OntologyError, match=hint):
            svc.add_datasource("f", str(data / name))
    with pytest.raises(OntologyError, match="not found"):
        svc.add_datasource("f", str(data / "missing.csv"))
    assert svc.store.datasource_by_name("f") is None


def test_hidden_files_are_never_read(svc, data):
    for hidden in (data / ".secret.csv", data / ".config" / "t.csv"):
        hidden.parent.mkdir(exist_ok=True)
        hidden.write_text("token\nabc\n", encoding="utf-8")
        with pytest.raises(OntologyError, match="Hidden"):
            svc.add_datasource("f", str(hidden))
    (data / "t.csv").write_text("a\n1\n", encoding="utf-8")
    assert list(_add(svc, data)) == ["t"]


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need a privilege on Windows")
def test_a_link_is_judged_by_what_it_points_to(svc, data, tmp_path):
    outside = tmp_path / "outside.csv"
    outside.write_text("a\n1\n", encoding="utf-8")
    (data / ".hidden.csv").write_text("a\n1\n", encoding="utf-8")
    (data / "to_hidden.csv").symlink_to(data / ".hidden.csv")
    with pytest.raises(OntologyError, match="Hidden"):
        svc.add_datasource("f", str(data / "to_hidden.csv"))
    (data / "link.csv").symlink_to(outside)
    (data / "ok.csv").write_text("a\n1\n", encoding="utf-8")
    svc.settings = replace(svc.settings, file_roots=(data,))
    svc.serves_http = True
    with pytest.raises(OntologyError, match="AUTO_ONTOLOGY_FILE_ROOTS"):
        svc.add_datasource("f", str(data / "link.csv"))
    result = svc.add_datasource("f", str(data))["files"]
    assert [t["table"] for t in result["tables"]] == ["ok"]
    assert {s["file"] for s in result["skipped"]} == {"link.csv", "to_hidden.csv"}


def test_http_reads_only_the_listed_folders(svc, data, tmp_path, caplog):
    (data / "t.csv").write_text("a\n1\n", encoding="utf-8")
    other = tmp_path / "database"  # shares the prefix of "data"
    other.mkdir()
    (other / "t.csv").write_text("a\n1\n", encoding="utf-8")
    svc.add_datasource("cli", str(other / "t.csv"))
    svc.serves_http = True
    with caplog.at_level(logging.WARNING), pytest.raises(OntologyError, match="none is set"):
        svc.add_datasource("f", str(data / "t.csv"))
    assert "file source refused" in caplog.text
    svc.settings = replace(svc.settings, file_roots=(data,))
    _add(svc, data / "t.csv")
    messages = set()
    for refused in (other / "t.csv", other / "missing.csv", data / ".." / "database" / "t.csv"):
        with pytest.raises(OntologyError, match="AUTO_ONTOLOGY_FILE_ROOTS") as exc:
            svc.add_datasource("g", str(refused))
        messages.add(str(exc.value))
    assert len(messages) == 1  # the answer does not tell whether the file exists
    with pytest.raises(OntologyError, match="AUTO_ONTOLOGY_FILE_ROOTS"):
        svc.scan_datasource("cli")
    assert _rows(svc, "SELECT a FROM t", "cli") == [[1]]


def test_network_paths_are_refused_before_they_are_resolved(svc, monkeypatch):
    monkeypatch.setattr(files.os.path, "realpath", lambda *_: pytest.fail("resolved"))
    for url in ("//host/share/t.csv", "\\\\host\\share\\t.csv", "file://host/share/t.csv"):
        with pytest.raises(OntologyError, match="local"):
            svc.add_datasource("f", url)


async def test_a_request_over_http_is_restricted_without_the_serve_command(svc, data):
    import uvicorn
    from fastmcp import Client
    from fastmcp.exceptions import ToolError

    from auto_ontology_mcp.server import build_server

    (data / "t.csv").write_text("a\n1\n", encoding="utf-8")
    mcp = build_server(svc.settings, svc)
    async with Client(mcp) as client:  # in memory, as over stdio
        assert (await client.call_tool("add_datasource", {"name": "f", "url": str(data / "t.csv")})).data["connected"]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(mcp.http_app(), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        async with Client(f"http://127.0.0.1:{port}/mcp") as client:
            with pytest.raises(ToolError, match="AUTO_ONTOLOGY_FILE_ROOTS"):
                await client.call_tool("add_datasource", {"name": "g", "url": str(data / "t.csv")})
            with pytest.raises(ToolError, match="AUTO_ONTOLOGY_FILE_ROOTS"):
                await client.call_tool("scan_datasource", {"datasource": "f"})
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_datasource_switch_and_rbac_apply_to_files(svc, data, tmp_path):
    (data / "t.csv").write_text("a\n1\n", encoding="utf-8")
    off = OntologyService(replace(svc.settings, allow_datasource_tools=False))
    with pytest.raises(OntologyError, match="disabled"):
        off.add_datasource("f", str(data / "t.csv"))
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"users": {"ann": {"role": "viewer"}}}), encoding="utf-8")
    viewer = OntologyService(replace(svc.settings, access_policy_path=policy, user="ann"))
    with pytest.raises(OntologyError, match="not permitted"):
        viewer.add_datasource("f", str(data / "t.csv"))


def test_size_and_row_limits(svc, data, monkeypatch):
    (data / "t.csv").write_text("a\n1\n2\n3\n", encoding="utf-8")
    monkeypatch.setattr(files, "MAX_ROWS", 2)
    with pytest.raises(OntologyError, match="more than 2 rows"):
        svc.add_datasource("f", str(data / "t.csv"))
    monkeypatch.setattr(files, "MAX_FILE_BYTES", 4)
    with pytest.raises(OntologyError, match="larger than"):
        svc.add_datasource("f", str(data / "t.csv"))


def test_zip_bombs_and_xml_entities_are_refused(svc, data, monkeypatch):
    bomb = write_xlsx(data / "bomb.xlsx", {"S": text_row("a") * 20_000})
    monkeypatch.setattr(files, "MAX_UNZIPPED_BYTES", 200_000)
    assert bomb.stat().st_size < 20_000
    with pytest.raises(OntologyError, match="unpacks to more"):
        svc.add_datasource("f", str(bomb))
    # A package that declares a small size and holds a large part.
    raw = bytearray(bomb.read_bytes())
    with zipfile.ZipFile(bomb) as z:
        size = z.getinfo("xl/worksheets/sheet1.xml").file_size
    lying = data / "lying.xlsx"
    lying.write_bytes(bytes(raw).replace(size.to_bytes(4, "little"), (100).to_bytes(4, "little")))
    with pytest.raises(OntologyError):
        svc.add_datasource("f", str(lying))
    entity = '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
    with pytest.raises(OntologyError, match="XML entities"):
        svc.add_datasource("f", str(write_xlsx(data / "lol.xlsx", {"S": text_row("a")}, prolog=entity)))


@pytest.mark.parametrize(("name", "content", "message"), [
    ("x.xlsx", "plain text", "not an .xlsx"), ("x.json", '{"a": 1}', "array of objects"), ("x.json", "[1, 2]", "must be an object"),
    ("x.json", "[{", "line 1"), ("x.jsonl", '{"a": 1}\n{"a": \n', "line 2"), ("x.json", "[" * 200_000, "damaged|not valid"),
    ("x.csv", 'a,b\n1,"secret-value"x\n', "broken quoting"),
])
def test_damaged_files_name_the_place_and_never_the_value(svc, data, name, content, message, caplog):
    (data / name).write_text(content, encoding="utf-8")
    with caplog.at_level(logging.DEBUG, logger="auto_ontology_mcp"), pytest.raises(OntologyError, match=message) as exc:
        svc.add_datasource("f", str(data / name))
    assert "secret-value" not in str(exc.value) + caplog.text


def test_logs_hold_counts_and_no_values(svc, data, caplog):
    (data / "people.csv").write_text("name,email\nAlice Kim,alice@example.com\n", encoding="utf-8")
    with caplog.at_level(logging.DEBUG, logger="auto_ontology_mcp"):
        _add(svc, data / "people.csv")
    assert "1 row(s)" in caplog.text
    assert "alice" not in caplog.text.lower()


def test_the_command_line_adds_scans_and_removes_files(data, tmp_path, monkeypatch, capsys):
    from auto_ontology_mcp.__main__ import main

    monkeypatch.setenv("AUTO_ONTOLOGY_HOME", str(tmp_path / "cli"))
    monkeypatch.setenv("AUTO_ONTOLOGY_SEMANTIC", "0")
    (data / "t.csv").write_text("a\n1\n", encoding="utf-8")
    monkeypatch.chdir(data)
    main(["add", "f", "t.csv"])
    assert json.loads(capsys.readouterr().out)["files"]["tables"][0]["rows"] == 1
    (data / "t.csv").write_text("a\n1\n2\n", encoding="utf-8")
    main(["scan", "f"])
    assert json.loads(capsys.readouterr().out)["files"]["tables"][0]["rows"] == 2
    main(["remove", "f"])
    assert not list((tmp_path / "cli" / "files").iterdir())


def test_roots_come_from_the_environment(monkeypatch, tmp_path):
    from auto_ontology_mcp.config import Settings

    assert Settings.from_env().file_roots == ()
    monkeypatch.setenv("AUTO_ONTOLOGY_FILE_ROOTS", os.pathsep.join([str(tmp_path / "a"), "", str(tmp_path / "b")]))
    assert Settings.from_env().file_roots == (tmp_path / "a", tmp_path / "b")
