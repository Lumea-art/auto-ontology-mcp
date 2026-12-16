"""CSV, TSV, JSON, JSONL and XLSX files as a datasource.

A file (or a folder of them) becomes a private SQLite copy under the ontology home, so scanning, join
inference, validation and ``run_sql`` work as on any database. The source is only read. The copy is built
next to the old one and swapped in at the end, so a failed conversion keeps the previous copy.

Values are kept as they are written: a column is numeric only when every value in it is a number that
survives the conversion, so ``00123``, 16-digit account numbers and dates stay text. An empty cell is NULL.
Whatever was renamed, filled or left out is counted in the result.

On the HTTP transport only folders named in ``AUTO_ONTOLOGY_FILE_ROOTS`` can be read. Paths are checked
after symlinks are resolved, hidden files are never read, and sizes are capped.
"""

from __future__ import annotations

import codecs
import csv
import io
import itertools
import json
import logging
import os
import re
import sqlite3
import stat
import tempfile
import unicodedata
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname
from xml.parsers import expat

from .errors import OntologyError

logger = logging.getLogger(__name__)

SUPPORTED = (".csv", ".tsv", ".json", ".jsonl", ".xlsx")
ROOTS_SETTING = "AUTO_ONTOLOGY_FILE_ROOTS"

MAX_FILE_BYTES = 500 * 1024 * 1024
MAX_LOADED_BYTES = 100 * 1024 * 1024  # .json and .xlsx, which are not read line by line
MAX_UNZIPPED_BYTES = 500 * 1024 * 1024
MAX_ZIP_ENTRIES = 10_000
MAX_ROWS = 5_000_000  # per table
MAX_COLUMNS = 1_000
MAX_TABLES = 200
_SAMPLE_ROWS = 20
# Part of every copy's stamp: raise it when the conversion changes, and old copies count as stale.
_FORMAT = 1


class Number(str):
    """A number as the file writes it, from a format that tells numbers from text (JSON, XLSX)."""

    __slots__ = ()


@dataclass
class FileAccess:
    """Which paths may be read. *restricted*: only those inside *roots* (the HTTP transport)."""

    roots: tuple[Path, ...] = ()
    restricted: bool = False

    def resolve(self, path: Path) -> Path:
        """The real path behind *path*, or an error that does not tell whether a refused path exists."""
        typed = Path(os.path.abspath(path.expanduser()))
        if str(path).startswith(("\\\\", "//")):  # resolving a network path already contacts its server
            raise self._refuse(typed, "Network paths cannot be read; copy the file to a local folder.")
        real = Path(os.path.realpath(typed))
        root = next((r for r in map(_real, self.roots) if real.is_relative_to(r)), None)
        if self.restricted and root is None:
            raise self._refuse(
                typed, f"This server reads files over HTTP only from the folders in {ROOTS_SETTING}"
                + ("." if self.roots else ", and none is set.") + " Ask its operator to add the folder.",
            )
        # A folder the operator listed may itself sit in a hidden one.
        parts = real.relative_to(root).parts if root else real.parts
        if any(part.startswith(".") for part in (*parts, *([typed.name] if parts else []))):
            raise self._refuse(typed, f"Hidden files and folders are not read: {typed}")
        return real

    @staticmethod
    def _refuse(path: Path, message: str) -> OntologyError:
        logger.warning("file source refused: %s", path)
        return OntologyError(message)


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path.expanduser()))


def is_file_url(url: str | None) -> bool:
    return (url or "").lower().startswith("file://")


def source_path(url: str) -> Path | None:
    """The path *url* names: a ``file://`` URL or a plain path. None for a database URL."""
    text = (url or "").strip()
    if is_file_url(text):
        parts = urlsplit(text.replace("?", "%3F").replace("#", "%23"))
        if parts.netloc not in ("", "localhost"):
            raise OntologyError("A file:// URL must name a local path, e.g. file:///Users/me/sales.csv.")
        return Path(url2pathname(parts.path))
    if not text or "\0" in text or "://" in text or re.match(r"sqlite:|duckdb:", text, re.I):
        return None
    return Path(text)


def display(url: str) -> str:
    """A ``file://`` URL with its path readable (no percent escapes)."""
    return unquote(url)


# ------------------------------------------------------------------ the copies
class FileCopies:
    """The SQLite copy of each file datasource, in *folder*."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def path(self, ds_id: str) -> Path:
        return self.folder / f"{ds_id}.sqlite"

    def engine_url(self, ds_id: str) -> str:
        path = self.path(ds_id)
        if not path.exists():
            raise FileNotFoundError("The files of this datasource are not converted yet; call scan_datasource.")
        return f"sqlite:///{path}"

    def remove(self, ds_id: str) -> None:
        self.path(ds_id).unlink(missing_ok=True)

    def build(self, ds_id: str, source: Path, access: FileAccess, before_swap: Callable[[], None]) -> dict[str, Any]:
        """Convert *source* and replace the copy; the report of what was read, changed and skipped."""
        real = access.resolve(source)
        files, skipped = _list_files(real, access)
        stamp = _stamp(real)  # before reading: a change made meanwhile leaves the copy stale
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle, name = tempfile.mkstemp(prefix=f"{ds_id}.", suffix=".tmp", dir=self.folder)  # created 0600
        os.close(handle)
        temp = Path(name)
        try:
            tables = _convert(files, temp, skipped, folder=real.is_dir())
            con = sqlite3.connect(temp)
            con.execute(f"PRAGMA user_version = {stamp}")
            con.close()
            with open(temp, "rb+") as written:
                os.fsync(written.fileno())
            before_swap()
            os.replace(temp, self.path(ds_id))
        except (OSError, sqlite3.Error) as exc:
            logger.warning("file source conversion failed: %s (%s)", real, type(exc).__name__)
            raise OntologyError(f"Could not convert {real.name}: {exc}. The previous copy, if any, is unchanged.") from exc
        except OntologyError:
            logger.warning("file source conversion refused: %s", real)
            raise
        finally:
            temp.unlink(missing_ok=True)
        logger.info(
            "file source converted: %s (%d table(s), %d row(s), %d skipped)",
            real, len(tables), sum(t["rows"] for t in tables), len(skipped),
        )
        return {"source": str(real), "tables": tables, **({"skipped": skipped} if skipped else {})}

    def stale(self, ds_id: str, url: str) -> str | None:
        """What to tell the reader when the files changed after the copy was made."""
        source = source_path(url)
        copy = self.path(ds_id)
        if source is None or not copy.exists():
            return None
        made = datetime.fromtimestamp(copy.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        try:
            current = _stamp(source)
        except OSError:
            return f"The source files can no longer be read; these rows come from the copy made at {made}."
        con = sqlite3.connect(f"{copy.as_uri()}?mode=ro", uri=True)
        try:
            stamp = con.execute("PRAGMA user_version").fetchone()[0]
        finally:
            con.close()
        if stamp == current:
            return None
        logger.info("file source is newer than its copy: %s", source)
        return f"The source files changed after the copy made at {made}, so these rows may be out of date. Call scan_datasource to read them again."


@dataclass
class _File:
    path: Path
    name: str


def _stamp(source: Path) -> int:
    """31 bits that change with the files; kept in the copy itself, so both are swapped together."""
    files = [source]
    if source.is_dir():
        files = [p for p in sorted(source.iterdir()) if _is_candidate(p) and p.exists()]
    state = [_FORMAT, *((f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in files)]
    return zlib.crc32(repr(state).encode()) & 0x7FFFFFFF


def _is_candidate(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED and not path.name.startswith((".", "~$"))  # hidden, or Excel's lock file


def _is_flagged_hidden(info: os.stat_result) -> bool:
    return bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 2)
        or getattr(info, "st_flags", 0) & getattr(stat, "UF_HIDDEN", 0x8000)
    )


def _list_files(real: Path, access: FileAccess) -> tuple[list[_File], list[dict[str, str]]]:
    """The files to convert and the ones left out, with the reason."""
    if not real.exists():
        raise OntologyError(f"File or folder not found: {real}. Give an absolute path, or a SQLAlchemy URL for a database.")
    skipped: list[dict[str, str]] = []
    if not real.is_dir():
        _check_format(real)
        info = real.stat()
        if _is_flagged_hidden(info):
            raise access._refuse(real, f"Hidden files and folders are not read: {real}")
        return [_File(real, real.name)], skipped
    files = []
    for entry in sorted(real.iterdir(), key=lambda p: p.name):
        if not _is_candidate(entry):
            if entry.is_file() and not entry.name.startswith((".", "~$")):
                skipped.append({"file": entry.name, "reason": "not a supported format"})
            continue
        try:
            target = access.resolve(entry)
            info = target.stat()
        except (OntologyError, OSError):
            skipped.append({"file": entry.name, "reason": "outside the allowed folders, hidden or unreadable"})
            continue
        if not stat.S_ISREG(info.st_mode) or _is_flagged_hidden(info):
            skipped.append({"file": entry.name, "reason": "hidden or not a regular file"})
            continue
        files.append(_File(target, entry.name))
    if not files:
        raise OntologyError(f"No {', '.join(SUPPORTED)} file in {real}.")
    if len(files) > MAX_TABLES:
        raise OntologyError(f"{real} holds {len(files)} files; at most {MAX_TABLES} can be read as one datasource.")
    return files, skipped


def _check_format(path: Path) -> None:
    suffix = path.suffix.lower()
    if suffix in SUPPORTED:
        return
    if suffix in (".parquet", ".pq"):
        hint = (
            "Parquet is read through DuckDB: create a DuckDB file with a view (CREATE VIEW sales AS SELECT * FROM "
            "'/path/sales.parquet') and register duckdb:////path/file.duckdb."
        )
    elif suffix in (".db", ".sqlite", ".sqlite3"):
        hint = f"This is a database: register it as sqlite:///{path}."
    elif suffix == ".duckdb":
        hint = f"This is a database: register it as duckdb:///{path}."
    elif suffix in (".xls", ".xlsm", ".xlsb", ".ods", ".numbers"):
        hint = "Save the workbook as .xlsx first."
    else:
        hint = f"Supported files: {', '.join(SUPPORTED)}."
    raise OntologyError(f"Cannot read {path.name} as a datasource. {hint}")


def _open(file: _File) -> BinaryIO:
    """Open the checked path itself: not a link put there since, and not a pipe or a device."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    stream = os.fdopen(os.open(file.path, flags), "rb")
    info = os.fstat(stream.fileno())
    limit = MAX_LOADED_BYTES if file.path.suffix.lower() in (".json", ".xlsx") else MAX_FILE_BYTES
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        stream.close()
        if not stat.S_ISREG(info.st_mode):
            raise OntologyError(f"{file.name} is not a regular file.")
        hint = " Save it as .jsonl or .csv." if limit == MAX_LOADED_BYTES else " Load it into a database instead."
        raise OntologyError(f"{file.name} is larger than the {limit // 1024 ** 2} MB limit.{hint}")
    return stream


# ------------------------------------------------------------------ conversion
@dataclass
class _Table:
    """Rows of one future table. *rows* starts over on each call and counts what it changes."""

    name: str
    source: str
    rows: Callable[[Counter], Iterator[list[Any]]]
    columns: Callable[[], list[str]] | None = None  # None: the first row holds the names
    loose: bool = False  # the format has no types (CSV): numbers arrive as text
    info: dict[str, Any] = field(default_factory=dict)


def _convert(files: list[_File], target: Path, skipped: list[dict[str, str]], *, folder: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    taken: set[str] = set()
    con = sqlite3.connect(target, isolation_level=None)
    try:
        con.execute("PRAGMA journal_mode = OFF")
        con.execute("PRAGMA synchronous = OFF")
        con.execute("BEGIN")
        for file in files:
            with _open(file) as stream:
                try:
                    for table in _READERS[file.path.suffix.lower()](stream, file, skipped, folder):
                        if len(out) >= MAX_TABLES:
                            raise OntologyError(f"More than {MAX_TABLES} tables; register the files in smaller folders.")
                        view = _write(con, table, taken)
                        if view is None:
                            skipped.append({"file": table.source, "reason": "no rows or no header"})
                        else:
                            out.append(view)
                except OntologyError as exc:
                    raise OntologyError(f"{file.name}: {exc}") from exc
                except (csv.Error, zipfile.BadZipFile, zlib.error, expat.ExpatError, RecursionError, ValueError,
                        LookupError, EOFError, NotImplementedError, RuntimeError) as exc:
                    # The message could quote a cell, so only its kind is passed on.
                    raise OntologyError(f"{file.name} is damaged or changed while it was read ({type(exc).__name__}).") from exc
        con.execute("COMMIT")
    finally:
        con.close()
    if not out:
        raise OntologyError("No table found: every file is empty or has no header row.")
    return out


_TEXT, _INT, _REAL, _BOOL, _POINT, _EXPONENT = 1, 2, 4, 8, 16, 32
_NUMBER = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?(?:[eE]([+-]?)\d+)?", re.ASCII)


def _kind(value: Any, loose: bool) -> int:
    if isinstance(value, bool):
        return _BOOL
    if not loose and not isinstance(value, Number):
        return _TEXT
    text = value.strip()
    found = _NUMBER.fullmatch(text)
    if found is None:
        return _TEXT
    whole, point, sign = found.groups()
    if point is None and sign is None:
        return _INT if len(whole) <= 15 else _TEXT
    if loose and sign == "":  # 12E5 in a CSV is as likely a code as a number
        return _TEXT
    if len(text) > 15 or sign is not None:
        try:
            if Decimal(repr(float(text))) != Decimal(text):
                return _TEXT
        except (InvalidOperation, OverflowError):
            return _TEXT
    return _REAL | (_POINT if point else 0) | (_EXPONENT if sign is not None else 0)


def _column_type(kinds: int, loose: bool) -> str:
    if not kinds or kinds & _TEXT or (kinds & _BOOL and kinds != _BOOL):
        return "TEXT"
    if kinds == _BOOL:
        return "BOOLEAN"
    if loose and kinds & _EXPONENT and not kinds & _POINT:
        return "TEXT"
    return "REAL" if kinds & _REAL else "INTEGER"


def _as_text(value: Any) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


_STORE: dict[str, Callable[[Any], Any]] = {"TEXT": _as_text, "INTEGER": int, "REAL": float, "BOOLEAN": int}


def _filled(row: list[Any]) -> int:
    return sum(v is not None for v in row)


def _write(con: sqlite3.Connection, table: _Table, taken: set[str]) -> dict[str, Any] | None:
    """Two passes over the rows: the first decides names and types, the second stores the values."""
    changes: Counter = Counter()
    rows = _not_blank(table.rows(changes), changes)
    skip = 0
    header: list[Any] = table.columns() if table.columns else []
    if table.columns is None:
        sample = list(itertools.islice(rows, _SAMPLE_ROWS))
        if not sample:
            return None
        # A report's title sits alone above a wider table.
        if max(map(_filled, sample)) >= 3:
            while skip < len(sample) - 1 and _filled(sample[skip]) == 1:
                skip += 1
        header = [None if v is None else _as_text(v) for v in sample[skip]]
        if skip:
            changes["title_rows_skipped"] = skip
        skip += 1
        rows = itertools.chain(sample[skip:], rows)
        while header and header[-1] is None:
            header.pop()
    if not header:
        return None

    width = len(header)
    kinds = [0] * width
    numbers, texts = [0] * width, [0] * width
    count = 0
    for row in rows:
        count += 1
        if count > MAX_ROWS:
            raise OntologyError(f"more than {MAX_ROWS:,} rows in one table; load it into a database instead.")
        while row and row[-1] is None and len(row) > width:
            row.pop()
        if len(row) > len(kinds):
            extra = len(row) - len(kinds)
            if len(row) > MAX_COLUMNS:
                raise OntologyError(f"more than {MAX_COLUMNS:,} columns.")
            kinds += [0] * extra
            numbers += [0] * extra
            texts += [0] * extra
        if table.columns is None and len(row) > width:
            changes["rows_longer_than_header"] += 1
        elif table.loose and len(row) < width:  # a workbook leaves empty cells out of every row
            changes["rows_shorter_than_header"] += 1
        for i, value in enumerate(row):
            if value is not None:
                kind = _kind(value, table.loose)
                kinds[i] |= kind
                if kind & _TEXT:
                    texts[i] += 1
                else:
                    numbers[i] += 1
    if len(kinds) > MAX_COLUMNS:
        raise OntologyError(f"more than {MAX_COLUMNS:,} columns.")

    header += [None] * (len(kinds) - width)
    kept = [i for i, name in enumerate(header) if kinds[i] or (name or "").strip()]
    if len(kept) < len(header):
        changes["empty_columns_dropped"] = len(header) - len(kept)
    names = _column_names([header[i] for i in kept], changes)
    types = [_column_type(kinds[i], table.loose) for i in kept]

    name = _unique(table.name, taken, changes)
    columns = ", ".join(f"{_quote(n)} {t}" for n, t in zip(names, types))
    con.execute(f"CREATE TABLE {_quote(name)} ({columns})")
    store = [(i, _STORE[t]) for i, t in zip(kept, types)]

    def values() -> Iterator[list[Any]]:
        ignored: Counter = Counter()
        for row in itertools.islice(_not_blank(table.rows(ignored), ignored), skip, None):
            size = len(row)
            yield [to(row[i]) if i < size and row[i] is not None else None for i, to in store]

    cursor = con.executemany(f"INSERT INTO {_quote(name)} VALUES ({', '.join('?' * len(names))})", values())
    if max(cursor.rowcount, 0) != count:
        raise OntologyError("the file changed while it was read; try again.")

    mixed = [
        f"{n}: text, because {texts[i]:,} of {texts[i] + numbers[i]:,} values are not plain numbers"
        for n, t, i in zip(names, types, kept) if t == "TEXT" and numbers[i] > 9 * texts[i] > 0
    ]
    view: dict[str, Any] = {"table": name, "source": table.source, "rows": count, "columns": len(names), **table.info}
    if changes:
        view["changed"] = dict(sorted(changes.items()))
    if mixed:
        view["mostly_numeric_columns"] = mixed
    if table.columns is None and all(v is None or _NUMBER.fullmatch(v.strip()) for v in header):
        view["note"] = "The first row was read as the header but holds only numbers; add a header row if it is data."
    logger.info("file table %s: %d row(s), %d column(s), changes=%s", name, count, len(names), dict(changes))
    return view


def _not_blank(rows: Iterator[list[Any]], changes: Counter) -> Iterator[list[Any]]:
    for row in rows:
        if any(v is not None for v in row):
            yield row
        else:
            changes["blank_rows_skipped"] += 1


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _column_names(raw: list[str | None], changes: Counter) -> list[str]:
    """Header names with their white space tidied; an empty one gets its position, a repeated one a number."""
    names = [re.sub(r"[\s\x00-\x1f\ufeff]+", " ", unicodedata.normalize("NFC", n or "")).strip() for n in raw]
    given = {n.casefold() for n in names if n}
    seen: set[str] = set()
    out = []
    for position, name in enumerate(names, 1):
        if not name:
            changes["empty_headers_named"] += 1
        elif name.casefold() in seen:
            changes["duplicate_headers_renamed"] += 1
        base = name or f"column_{position}"
        candidate, n = base, 2
        while candidate.casefold() in seen or (candidate != name and candidate.casefold() in given):
            candidate, n = f"{base}_{n}", n + 1
        seen.add(candidate.casefold())
        out.append(candidate)
    return out


def _table_name(text: str) -> str:
    # macOS can store a Korean file name as separate letters; a query spells it composed.
    name = re.sub(r"\W+", "_", unicodedata.normalize("NFC", text)).strip("_") or "table_1"
    return f"t_{name}" if name[0].isdigit() or name.lower().startswith("sqlite_") else name


def _unique(name: str, taken: set[str], changes: Counter) -> str:
    candidate, n = name, 2
    while candidate.casefold() in taken:
        candidate, n = f"{name}_{n}", n + 1
    if candidate != name:
        changes["table_renamed"] = 1
    taken.add(candidate.casefold())
    return candidate


# ------------------------------------------------------------------ CSV and TSV
def _encoding(stream: BinaryIO) -> str:
    """UTF-8 (with or without a byte order mark), UTF-16 with one, or CP949; decided on the whole file."""
    stream.seek(0)
    start = stream.read(4)
    if start.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    for encoding in ("utf-8-sig", "cp949"):
        stream.seek(0)
        decoder = codecs.getincrementaldecoder(encoding)()
        try:
            while chunk := stream.read(1 << 20):
                decoder.decode(chunk)
            decoder.decode(b"", final=True)
            return encoding
        except UnicodeDecodeError:
            continue
    raise OntologyError("the text is neither UTF-8 nor CP949; save the file as UTF-8.")


def _text(stream: BinaryIO, encoding: str) -> io.TextIOWrapper:
    stream.seek(0)
    # A duplicate descriptor, so closing the wrapper leaves the checked file open for the next pass.
    raw = os.fdopen(os.dup(stream.fileno()), "rb")
    raw.seek(0)
    return io.TextIOWrapper(raw, encoding=encoding, newline="")


def _delimiter(sample: str, suffix: str) -> str:
    if suffix == ".tsv":
        return "\t"
    best, best_score = ",", (0.0, 0)
    for delimiter in (",", "\t", ";"):
        counts: Counter = Counter()
        try:
            for row in itertools.islice(csv.reader(io.StringIO(sample, newline=""), delimiter=delimiter), 50):
                if any(c.strip() for c in row):
                    counts[len(row)] += 1
        except csv.Error:
            continue
        counts_wide = {n: c for n, c in counts.items() if n > 1}
        if counts_wide:
            columns, rows = max(counts_wide.items(), key=lambda x: (x[1], x[0]))
            score = (rows / counts.total(), columns)
            if score > best_score:
                best, best_score = delimiter, score
    return best


def _read_delimited(stream: BinaryIO, file: _File, skipped: list[dict[str, str]], folder: bool) -> Iterator[_Table]:
    encoding = _encoding(stream)
    with _text(stream, encoding) as text:
        sample = text.read(1 << 16)
    if len(sample) == 1 << 16:
        sample = sample[: sample.rfind("\n") + 1] or sample
    declared = re.match(r"sep=(.)\r?\n", sample)  # Excel's own hint line
    delimiter = declared.group(1) if declared else _delimiter(sample, file.path.suffix.lower())

    def rows(changes: Counter) -> Iterator[list[Any]]:
        with _text(stream, encoding) as text:
            if declared:
                text.readline()
            reader = csv.reader(text, delimiter=delimiter, strict=True)
            try:
                for row in reader:
                    for i, cell in enumerate(row):
                        if not cell or cell.isspace():
                            if cell:
                                changes["whitespace_cells_to_null"] += 1
                            row[i] = None
                    yield row
            except csv.Error as exc:
                raise OntologyError(
                    f"broken quoting or an oversized cell near line {reader.line_num:,} ({str(exc).split(':')[0]})."
                ) from exc

    info = {"encoding": "utf-8" if encoding == "utf-8-sig" else encoding}
    yield _Table(_table_name(Path(file.name).stem), file.name, rows, loose=True, info=info)


# ------------------------------------------------------------------ JSON and JSONL
def _parse_json(text: str) -> Any:
    return json.loads(text, parse_int=Number, parse_float=Number, parse_constant=str)


def _json_cell(value: Any) -> Any:
    return _dump(value) if isinstance(value, (dict, list)) else value


def _dump(value: Any) -> str:
    """JSON text with every number as the file writes it."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)}: {_dump(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(_dump, value)) + "]"
    return str(value) if isinstance(value, Number) else json.dumps(value, ensure_ascii=False)


def _json_table(name: str, file: _File, records: Callable[[], Iterator[Any]], info: dict[str, Any]) -> _Table:
    keys: dict[str, int] = {}
    for record in records():
        if not isinstance(record, dict):
            raise OntologyError("every item must be an object ({\"column\": value, ...}).")
        for key in record:
            keys.setdefault(key, len(keys))
        if len(keys) > MAX_COLUMNS:
            raise OntologyError(f"more than {MAX_COLUMNS:,} different keys.")

    def rows(changes: Counter) -> Iterator[list[Any]]:
        for record in records():
            row: list[Any] = [None] * len(keys)
            for key, value in record.items():
                row[keys[key]] = _json_cell(value)
                if isinstance(value, (dict, list)):
                    changes["nested_values_kept_as_json_text"] += 1
            yield row

    return _Table(name, file.name, rows, columns=lambda: list(keys), info=info)


def _read_json(stream: BinaryIO, file: _File, skipped: list[dict[str, str]], folder: bool) -> Iterator[_Table]:
    encoding = _encoding(stream)
    with _text(stream, encoding) as text:
        try:
            data = _parse_json(text.read())
        except json.JSONDecodeError as exc:
            raise OntologyError(f"not valid JSON at line {exc.lineno:,}.") from exc
    if not isinstance(data, list):
        raise OntologyError("the top level must be an array of objects ([{...}, {...}]); one object per line is .jsonl.")
    yield _json_table(_table_name(Path(file.name).stem), file, lambda: iter(data), {})


def _read_jsonl(stream: BinaryIO, file: _File, skipped: list[dict[str, str]], folder: bool) -> Iterator[_Table]:
    encoding = _encoding(stream)

    def records() -> Iterator[Any]:
        with _text(stream, encoding) as text:
            for number, line in enumerate(text, 1):
                if line.strip():
                    try:
                        yield _parse_json(line)
                    except json.JSONDecodeError as exc:
                        raise OntologyError(f"not valid JSON at line {number:,}.") from exc

    yield _json_table(_table_name(Path(file.name).stem), file, records, {})


# ------------------------------------------------------------------ XLSX
class _Workbook:
    """The parts of an XLSX package, read with a cap on their unpacked size and no document type."""

    def __init__(self, stream: BinaryIO) -> None:
        stream.seek(0)
        try:
            self.zip = zipfile.ZipFile(stream)
        except zipfile.BadZipFile as exc:
            raise OntologyError("not an .xlsx workbook, or protected with a password.") from exc
        entries = self.zip.infolist()
        if len(entries) > MAX_ZIP_ENTRIES or sum(e.file_size for e in entries) > MAX_UNZIPPED_BYTES:
            logger.warning("xlsx refused: %d part(s) over the unpacked size limit", len(entries))
            raise OntologyError(f"the workbook unpacks to more than {MAX_UNZIPPED_BYTES // 1024 ** 2} MB.")
        self.names = {e.filename for e in entries}

    def parse(self, part: str, start: Callable[[str, dict[str, str]], None], end: Callable[[str], None],
              text: Callable[[str], None] | None = None) -> Iterator[None]:
        """Feed *part* to the handlers, with local element names, pausing after each chunk."""
        parser = expat.ParserCreate(namespace_separator=" ")
        parser.buffer_text = True

        def refuse(*_: Any) -> None:
            logger.warning("xlsx refused: a document type declaration in a part")
            raise OntologyError("the workbook declares XML entities, which a spreadsheet never does.")

        parser.StartDoctypeDeclHandler = refuse
        parser.EntityDeclHandler = refuse
        parser.StartElementHandler = lambda tag, attrs: start(
            tag.rpartition(" ")[2], {k.rpartition(" ")[2]: v for k, v in attrs.items()}
        )
        parser.EndElementHandler = lambda tag: end(tag.rpartition(" ")[2])
        if text is not None:
            parser.CharacterDataHandler = text
        read = 0
        with self.zip.open(part) as stream:
            while chunk := stream.read(1 << 16):
                read += len(chunk)
                if read > MAX_UNZIPPED_BYTES:  # whatever the package's own table of sizes says
                    raise OntologyError("the workbook unpacks to more than it declares.")
                parser.Parse(chunk, False)
                yield
        parser.Parse(b"", True)
        yield

    def read(self, part: str, start: Callable[[str, dict[str, str]], None], end: Callable[[str], None] = lambda _: None,
             text: Callable[[str], None] | None = None) -> None:
        for _ in self.parse(part, start, end, text):
            pass

    def relations(self, part: str) -> dict[str, tuple[str, str]]:
        """Relation id → (kind, part) of *part* ("" for the package)."""
        folder, _, name = part.rpartition("/")
        rels = f"{folder}/_rels/{name}.rels" if folder else f"_rels/{name}.rels"
        out: dict[str, tuple[str, str]] = {}

        def start(tag: str, attrs: dict[str, str]) -> None:
            if tag == "Relationship" and attrs.get("TargetMode") != "External":
                target = attrs.get("Target", "")
                path = target.lstrip("/") if target.startswith("/") else os.path.normpath(f"{folder}/{target}").replace("\\", "/").lstrip("/")
                out[attrs.get("Id", "")] = (attrs.get("Type", "").rpartition("/")[2], path)

        if rels in self.names:
            self.read(rels, start)
        return out


_BUILTIN_DATES = {*range(14, 18), 22, *range(27, 37), *range(50, 59)}
_BUILTIN_TIMES = {18, 19, 20, 21, 45, 47}


def _number_format(number: int, code: str | None) -> Any:
    """What a cell format makes of a number: "date", "time", "elapsed", a width of leading zeros, or None."""
    if number == 46:
        return "elapsed"
    if code is None:
        return "date" if number in _BUILTIN_DATES else "time" if number in _BUILTIN_TIMES else None
    code = code.split(";")[0]
    if re.search(r"\[(h+|m+|s+)\]", code, re.I):
        return "elapsed"
    bare = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]|_.|\*.', "", code)
    if re.fullmatch(r"0{2,}", bare):
        return len(bare)
    if re.search(r"general|[#0?]", bare, re.I) and not re.search(r"[yd]", bare, re.I):
        return "time" if re.search(r"h|s", bare, re.I) and ":" in bare else None
    if re.search(r"[yd]", bare, re.I) or re.search(r"mmm", bare, re.I):
        return "date"
    return "time" if re.search(r"[hs]", bare, re.I) else None


def _serial(lexeme: str, kind: str, date1904: bool) -> str | None:
    """An Excel date number as ISO text; None when it is not a date Excel would show."""
    try:
        value = float(lexeme)
        days = int(value)
        millis = round((value - days) * 86_400_000)
        if value < 0 or value >= 2_958_466:
            return None
        clock = _clock(millis)
        if kind == "elapsed":
            total = days * 86_400_000 + millis
            return _clock(total)
        if days == 0 and not date1904:
            return clock
        if not date1904 and days == 60:
            return None  # 1900-02-29, a day that only Excel has
        epoch = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 31 if days < 60 else 30)
        moment = epoch + timedelta(days=days, milliseconds=millis)
    except (ValueError, OverflowError):
        return None
    if not millis and kind == "date":
        return moment.date().isoformat()
    return moment.isoformat(sep=" ", timespec="milliseconds" if millis % 1000 else "seconds")


def _clock(millis: int) -> str:
    seconds, rest = divmod(millis, 1000)
    text = f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    return f"{text}.{rest:03d}" if rest else text


def _plain(lexeme: str) -> Any:
    """An XLSX number without an exponent where that writes the same value."""
    if "E" in lexeme.upper():
        try:
            number = Decimal(lexeme)
            if abs(number.adjusted()) <= 30:
                return Number(format(number, "f"))
        except InvalidOperation:
            return lexeme
    return Number(lexeme)


def _column_index(ref: str) -> int | None:
    letters = re.match(r"[A-Z]{1,3}", ref)
    if letters is None:
        return None
    index = 0
    for letter in letters.group():
        index = index * 26 + ord(letter) - 64
    return index - 1


def _read_xlsx(stream: BinaryIO, file: _File, skipped: list[dict[str, str]], folder: bool) -> Iterator[_Table]:
    book = _Workbook(stream)
    main = next((p for kind, p in book.relations("").values() if kind == "officeDocument"), "xl/workbook.xml")
    if main not in book.names:
        raise OntologyError("not an .xlsx workbook.")
    sheets: list[tuple[str, str, str]] = []
    date1904 = False

    def workbook(tag: str, attrs: dict[str, str]) -> None:
        nonlocal date1904
        if tag == "sheet":
            sheets.append((attrs.get("name", ""), attrs.get("id", ""), attrs.get("state", "visible")))
        elif tag == "workbookPr":
            date1904 = attrs.get("date1904") in ("1", "true")

    book.read(main, workbook)
    relations = book.relations(main)
    parts = {kind: part for kind, part in relations.values()}
    strings = _shared_strings(book, parts.get("sharedStrings"))
    formats = _cell_formats(book, parts.get("styles"))
    stem = Path(file.name).stem
    for title, rel, state in sheets:
        kind, part = relations.get(rel, ("", ""))
        source = f"{file.name} › {title}"
        if kind != "worksheet" or part not in book.names:
            skipped.append({"file": source, "reason": "not a worksheet"})
            continue
        if state != "visible":
            skipped.append({"file": source, "reason": "hidden sheet"})
            continue
        # Sheet1 says nothing: the file's name does. Any other name is kept, so adding a sheet renames none.
        default = re.fullmatch(r"(?:sheet|시트)\s*(\d+)", title.strip(), re.I)
        if default:
            name = stem if default.group(1) == "1" else f"{stem}_{title}"
        else:
            name = f"{stem}_{title}" if folder else title

        def rows(changes: Counter, part: str = part) -> Iterator[list[Any]]:
            return _sheet_rows(book, part, strings, formats, date1904, changes)

        yield _Table(_table_name(name), source, rows)


def _shared_strings(book: _Workbook, part: str | None) -> list[str]:
    out: list[str] = []
    if not part or part not in book.names:
        return out
    pieces: list[str] = []
    state = {"text": False, "phonetic": False}

    def start(tag: str, _: dict[str, str]) -> None:
        if tag == "si":
            pieces.clear()
        elif tag == "rPh":
            state["phonetic"] = True
        elif tag == "t":
            state["text"] = not state["phonetic"]

    def end(tag: str) -> None:
        if tag == "si":
            out.append("".join(pieces))
        elif tag == "rPh":
            state["phonetic"] = False
        elif tag == "t":
            state["text"] = False

    book.read(part, start, end, lambda data: pieces.append(data) if state["text"] else None)
    return out


def _cell_formats(book: _Workbook, part: str | None) -> list[Any]:
    codes: dict[int, str] = {}
    used: list[int] = []
    inside = False

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal inside
        if tag == "numFmt":
            codes[int(attrs.get("numFmtId", "0"))] = attrs.get("formatCode", "")
        elif tag == "cellXfs":
            inside = True
        elif tag == "xf" and inside:
            used.append(int(attrs.get("numFmtId", "0")))

    def end(tag: str) -> None:
        nonlocal inside
        if tag == "cellXfs":
            inside = False

    if part and part in book.names:
        book.read(part, start, end)
    return [_number_format(n, codes.get(n)) for n in used]


def _sheet_rows(book: _Workbook, part: str, strings: list[str], formats: list[Any], date1904: bool,
                changes: Counter) -> Iterator[list[Any]]:
    ready: list[list[Any]] = []
    row: list[Any] = []
    pieces: list[str] = []
    cell: dict[str, str] = {}
    reading = phonetic = False

    def value() -> Any:
        raw, kind = "".join(pieces), cell.get("t", "n")
        if kind == "e":
            changes["error_cells_to_null"] += 1
            return None
        if kind == "s":
            raw = strings[int(raw)] if raw else ""
        if kind in ("s", "str", "inlineStr", "d"):
            if raw and raw.isspace():
                changes["whitespace_cells_to_null"] += 1
            return raw if raw and not raw.isspace() else None
        if not raw:
            return None
        if kind == "b":
            return raw in ("1", "true")
        style = int(cell.get("s", "0"))
        shown = formats[style] if style < len(formats) else None
        if isinstance(shown, int):
            return raw.zfill(shown) if raw.isdigit() else _plain(raw)
        if shown:
            text = _serial(raw, shown, date1904)
            if text is not None:
                return text
            changes["dates_left_as_numbers"] += 1
        return _plain(raw)

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal row, cell, reading, phonetic
        if tag == "row":
            row = []
        elif tag == "c":
            cell = attrs
            pieces.clear()
        elif tag == "rPh":
            phonetic = True
        elif tag in ("v", "t"):
            reading = not phonetic

    def end(tag: str) -> None:
        nonlocal reading, phonetic
        if tag in ("v", "t"):
            reading = False
        elif tag == "rPh":
            phonetic = False
        elif tag == "c":
            found = value()
            if found is not None:
                index = _column_index(cell.get("r", ""))
                index = len(row) if index is None else index
                if index >= MAX_COLUMNS:
                    raise OntologyError(f"more than {MAX_COLUMNS:,} columns.")
                row.extend([None] * (index + 1 - len(row)))
                row[index] = found
            elif "r" not in cell:
                row.append(None)
        elif tag == "row":
            ready.append(row)

    for _ in book.parse(part, start, end, lambda data: pieces.append(data) if reading else None):
        yield from ready
        ready.clear()


_READERS: dict[str, Callable[[BinaryIO, _File, list[dict[str, str]], bool], Iterator[_Table]]] = {
    ".csv": _read_delimited,
    ".tsv": _read_delimited,
    ".json": _read_json,
    ".jsonl": _read_jsonl,
    ".xlsx": _read_xlsx,
}
