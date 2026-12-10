import argparse
import codecs
import csv
import json
import os
import sqlite3
from datetime import datetime, timezone

import pytest

from agents_parser import db
from agents_parser import export as export_module


FIXED_NOW = datetime(2026, 1, 31, 12, 0, 0, tzinfo=timezone.utc)
SOURCE_HEADER = ["username", "title", "subscribers", "status", "score", "found_via", "first_seen", "last_seen"]
LEAD_HEADER = [
    "key",
    "type",
    "handle",
    "url",
    "score",
    "status",
    "keywords",
    "geo_tags",
    "strength",
    "mentions",
    "first_seen",
    "last_seen",
    "context",
    "first_source",
]


def iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "leads.db")
    db.init_db(connection)
    yield connection
    connection.close()


def read_export(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle, delimiter=";"))


def add_source(connection, username, **kwargs):
    kwargs.setdefault("url", f"https://t.me/{username}")
    kwargs.setdefault("now", FIXED_NOW)
    return db.upsert_source(connection, username=username, **kwargs)


def test_empty_database_creates_bom_crlf_files_with_exact_headers(conn, tmp_path):
    out_dir = tmp_path / "export"

    result = export_module.run_export(conn, out_dir)

    assert result == {"sources_rows": 0, "leads_rows": 0, "out_dir": str(out_dir)}
    for name, header in (("sources.csv", SOURCE_HEADER), ("leads.csv", LEAD_HEADER)):
        path = out_dir / name
        assert path.exists()
        raw = path.read_bytes()
        assert raw.startswith(codecs.BOM_UTF8)
        assert raw.endswith(b"\r\n")
        assert read_export(path) == [header]


def test_export_exact_columns_values_order_and_first_source_join(conn, tmp_path):
    alpha_id = add_source(conn, "alpha", title="Alpha", subscribers=5, found_via="seed")
    zeta_id = add_source(conn, "zeta", title="Zeta", subscribers=6, found_via="seed")
    mid_id = add_source(conn, "mid", title="Mid", subscribers=7, found_via="catalog")
    conn.execute("UPDATE sources SET score=5.0 WHERE id IN (?, ?)", (alpha_id, zeta_id))
    conn.execute("UPDATE sources SET score=9.5 WHERE id=?", (mid_id,))

    high_id = db.upsert_lead(
        conn,
        key="u:high",
        type="bot",
        handle="@high",
        url="t.me/high",
        first_source_id=alpha_id,
        keywords="deposit",
        geo_tags="gcash",
        strength=4.0,
        context="cash context",
        now=FIXED_NOW,
    )
    alpha_lead_id = db.upsert_lead(
        conn,
        key="u:alpha",
        type="user",
        handle="@alpha",
        url="t.me/alpha",
        first_source_id=alpha_id,
        now=FIXED_NOW,
    )
    zeta_lead_id = db.upsert_lead(
        conn,
        key="u:zeta",
        type="link",
        handle=None,
        url=None,
        first_source_id=zeta_id,
        now=FIXED_NOW,
    )
    conn.execute("UPDATE leads SET score=10.0 WHERE id=?", (high_id,))
    conn.execute("UPDATE leads SET score=3.25 WHERE id IN (?, ?)", (alpha_lead_id, zeta_lead_id))
    conn.commit()

    result = export_module.run_export(conn, tmp_path / "export")

    assert result["sources_rows"] == 3
    assert result["leads_rows"] == 3
    source_rows = read_export(tmp_path / "export" / "sources.csv")
    lead_rows = read_export(tmp_path / "export" / "leads.csv")
    assert source_rows[0] == SOURCE_HEADER
    assert lead_rows[0] == LEAD_HEADER
    assert [row[0] for row in source_rows[1:]] == ["mid", "alpha", "zeta"]
    assert [row[0] for row in lead_rows[1:]] == ["u:high", "u:alpha", "u:zeta"]
    assert source_rows[1] == [
        "mid",
        "Mid",
        "7",
        "candidate",
        "9.5",
        "catalog",
        iso(FIXED_NOW),
        iso(FIXED_NOW),
    ]
    assert lead_rows[1] == [
        "u:high",
        "bot",
        "'@high",
        "t.me/high",
        "10.0",
        "new",
        "deposit",
        "gcash",
        "4.0",
        "1",
        iso(FIXED_NOW),
        iso(FIXED_NOW),
        "cash context",
        "alpha",
    ]
    assert lead_rows[2][-1] == "alpha"
    assert lead_rows[3][-1] == "zeta"
    assert lead_rows[3][2] == ""
    assert lead_rows[3][3] == ""


def test_export_includes_context_and_null_first_source_as_empty(conn, tmp_path):
    source_id = add_source(conn, "contextsource")
    linked = db.upsert_lead(
        conn,
        key="u:linked",
        type="user",
        first_source_id=source_id,
        context="found near payment agent",
        now=FIXED_NOW,
    )
    unlinked = db.upsert_lead(conn, key="u:unlinked", type="link", context="", now=FIXED_NOW)
    assert linked != unlinked

    export_module.run_export(conn, tmp_path / "export")

    rows = read_export(tmp_path / "export" / "leads.csv")[1:]
    by_key = {row[0]: row for row in rows}
    assert by_key["u:linked"][12] == "found near payment agent"
    assert by_key["u:linked"][13] == "contextsource"
    assert by_key["u:unlinked"][12] == ""
    assert by_key["u:unlinked"][13] == ""


def test_dangling_first_source_reference_exports_empty(conn, tmp_path):
    conn.execute("PRAGMA foreign_keys=OFF")
    db.upsert_lead(conn, key="u:dangling", type="link", first_source_id=99999, now=FIXED_NOW)

    export_module.run_export(conn, tmp_path / "export")

    rows = read_export(tmp_path / "export" / "leads.csv")
    assert rows[1][0] == "u:dangling"
    assert rows[1][13] == ""


def test_null_values_empty_and_score_rounded_to_two_decimals(conn, tmp_path):
    source_id = add_source(conn, "nullsource", title=None, subscribers=None, found_via=None)
    conn.execute("UPDATE sources SET score=1.236 WHERE id=?", (source_id,))
    lead_id = db.upsert_lead(conn, key="u:nulllead", type="link", handle=None, url=None, now=FIXED_NOW)
    conn.execute("UPDATE leads SET score=2.345 WHERE id=?", (lead_id,))
    conn.commit()

    export_module.run_export(conn, tmp_path / "export")

    source_row = read_export(tmp_path / "export" / "sources.csv")[1]
    lead_row = read_export(tmp_path / "export" / "leads.csv")[1]
    assert source_row[1] == ""
    assert source_row[2] == ""
    assert source_row[4] == "1.24"
    assert source_row[5] == ""
    assert lead_row[2] == ""
    assert lead_row[3] == ""
    assert lead_row[4] == "2.35"


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("=HYPERLINK(..)", "'=HYPERLINK(..)"),
        ("+cmd", "'+cmd"),
        ("-2+3", "'-2+3"),
        ("@sum", "'@sum"),
        ("\t=cmd", "'=cmd"),
        ("\n+1", "'+1"),
        ("  =2", "'=2"),
        ("＝1+1", "'＝1+1"),
        ("＋cmd", "'＋cmd"),
        ("－2+3", "'－2+3"),
        ("＠sum", "'＠sum"),
        ("\x00\x1f=cmd", "'=cmd"),
    ],
)
def test_csv_injection_prefixes_dangerous_cells_after_stripping_leading_controls(
    conn, tmp_path, raw_value, expected
):
    add_source(conn, "badsource", title=raw_value)

    export_module.run_export(conn, tmp_path / "export")

    rows = read_export(tmp_path / "export" / "sources.csv")
    assert rows[1][1] == expected
    raw_text = (tmp_path / "export" / "sources.csv").read_text(encoding="utf-8-sig")
    assert expected in raw_text


def test_csv_round_trip_preserves_semicolons_quotes_and_embedded_newlines(conn, tmp_path):
    title = 'Title; with "quotes"\nnext line'
    context = 'first; "quoted" context\nsecond line'
    source_id = add_source(conn, "roundtrip", title=title)
    db.upsert_lead(
        conn,
        key="u:roundtrip",
        type="user",
        first_source_id=source_id,
        context=context,
        now=FIXED_NOW,
    )

    export_module.run_export(conn, tmp_path / "export")

    source_rows = read_export(tmp_path / "export" / "sources.csv")
    lead_rows = read_export(tmp_path / "export" / "leads.csv")
    assert source_rows[1][1] == title
    assert lead_rows[1][12] == context
    raw = (tmp_path / "export" / "sources.csv").read_bytes()
    assert raw.startswith(codecs.BOM_UTF8)
    assert b"\r\n" in raw


def test_existing_files_are_overwritten_atomically_after_successful_write(conn, tmp_path):
    add_source(conn, "overwrite")
    out_dir = tmp_path / "export"
    export_module.run_export(conn, out_dir)
    first_contents = (out_dir / "sources.csv").read_bytes()
    (out_dir / "sources.csv").write_bytes(b"corrupt old contents")

    export_module.run_export(conn, out_dir)

    assert (out_dir / "sources.csv").read_bytes() == first_contents
    assert not (out_dir / "sources.csv.tmp").exists()
    assert not (out_dir / "leads.csv.tmp").exists()


def test_interrupted_write_leaves_previous_csv_intact(conn, tmp_path, monkeypatch):
    add_source(conn, "crashsafe")
    out_dir = tmp_path / "export"
    export_module.run_export(conn, out_dir)
    old_contents = (out_dir / "sources.csv").read_bytes()
    real_writer = csv.writer

    class FailingWriter:
        def __init__(self, *args, **kwargs):
            self.inner = real_writer(*args, **kwargs)
            self.rows = 0

        def writerow(self, row):
            if self.rows == 1:
                raise OSError("simulated disk failure")
            self.rows += 1
            return self.inner.writerow(row)

    monkeypatch.setattr(csv, "writer", FailingWriter)
    with pytest.raises(export_module.ExportError):
        export_module.run_export(conn, out_dir)

    assert (out_dir / "sources.csv").read_bytes() == old_contents


def test_missing_or_schema_less_database_raises_export_error_with_path_and_reason(conn, tmp_path):
    conn.close()
    missing = tmp_path / "missing.db"
    connection = db.connect(missing)
    try:
        with pytest.raises(export_module.ExportError) as excinfo:
            export_module.run_export(connection, tmp_path / "export")
    finally:
        connection.close()
    message = str(excinfo.value)
    assert str(missing) in message
    assert "sources" in message or "no such table" in message.lower()


def test_non_sqlite_database_raises_export_error_with_path_and_reason(tmp_path):
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"this is not sqlite")
    connection = db.connect(corrupt)
    try:
        with pytest.raises(export_module.ExportError) as excinfo:
            export_module.run_export(connection, tmp_path / "export")
    finally:
        connection.close()
    message = str(excinfo.value)
    assert str(corrupt) in message
    assert "not a database" in message.lower() or "file is not" in message.lower()


def test_out_dir_unavailable_raises_export_error_with_path(conn, tmp_path):
    blocking_file = tmp_path / "not-a-directory"
    blocking_file.write_text("occupied", encoding="utf-8")

    with pytest.raises(export_module.ExportError) as excinfo:
        export_module.run_export(conn, blocking_file)

    assert str(blocking_file) in str(excinfo.value)


def test_write_os_error_raises_export_error_and_does_not_mask_it_as_success(conn, tmp_path, monkeypatch):
    add_source(conn, "writeerror")
    real_replace = os.replace

    def failing_replace(source, target):
        raise PermissionError("simulated read-only target")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(export_module.ExportError) as excinfo:
        export_module.run_export(conn, tmp_path / "export")
    monkeypatch.setattr(os, "replace", real_replace)

    assert "simulated read-only target" in str(excinfo.value)


def test_sqlite_error_after_first_successful_read_is_not_masked(conn, tmp_path):
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("DROP TABLE leads")
    conn.commit()

    with pytest.raises(sqlite3.Error) as excinfo:
        export_module.run_export(conn, tmp_path / "export")

    assert not isinstance(excinfo.value, export_module.ExportError)


def test_non_os_error_inside_write_is_not_masked_as_export_error(conn, tmp_path, monkeypatch):
    add_source(conn, "programdefect")

    class BrokenWriter:
        def __init__(self, *args, **kwargs):
            pass

        def writerow(self, row):
            raise RuntimeError("programming defect")

    monkeypatch.setattr(csv, "writer", BrokenWriter)
    with pytest.raises(RuntimeError) as excinfo:
        export_module.run_export(conn, tmp_path / "export")

    assert not isinstance(excinfo.value, export_module.ExportError)
    assert str(excinfo.value) == "programming defect"


def test_leading_whitespace_is_removed_even_without_dangerous_prefix(conn, tmp_path):
    add_source(conn, "spacestripped", title="  safe title")

    export_module.run_export(conn, tmp_path / "export")

    rows = read_export(tmp_path / "export" / "sources.csv")
    assert rows[1][1] == "safe title"


def test_export_register_has_no_side_effects_and_handler_prints_json(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    export_module.register(subparsers)

    args = parser.parse_args(["export"])
    assert args.db_path == "data/leads.db"
    assert args.out_dir == "data/export"
    assert callable(args.handler)
    assert not (tmp_path / "data").exists()

    db_path = tmp_path / "real.db"
    connection = db.connect(db_path)
    db.init_db(connection)
    connection.close()
    out_dir = tmp_path / "csv-out"
    args = parser.parse_args(["export", "--db-path", str(db_path), "--out-dir", str(out_dir)])
    assert args.handler(args) == 0
    output = json.loads(capsys.readouterr().out)
    assert output == {"sources_rows": 0, "leads_rows": 0, "out_dir": str(out_dir)}
    assert (out_dir / "sources.csv").exists()
    assert (out_dir / "leads.csv").exists()
