"""Crash-safe CSV export of sources and leads for the owner.

CSV injection mitigation is deliberately two-layered: leading whitespace/control
characters are removed entirely, and a remaining dangerous first character receives
an apostrophe prefix.  The apostrophe is only a mitigation: Excel can interpret cells
differently after save/reopen, so removal of the dangerous whitespace/control prefix
is the second line of defense.  Files are written as ``<name>.csv.tmp`` and then
atomically moved over the target with ``os.replace``; if the process is interrupted
before that final rename, the previous CSV remains intact.
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
import unicodedata
from pathlib import Path

from .db import connect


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

_DANGEROUS_FIRST_CHARACTERS = frozenset({"=", "+", "-", "@", "＝", "＋", "－", "＠"})


class ExportError(RuntimeError):
    """A database readability or export-filesystem writability failure."""


def _database_path(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None:
        return ""
    return str(row[2] or "")


def _fetch_rows(conn: sqlite3.Connection) -> tuple[list[tuple], list[tuple]]:
    database_path = ""
    try:
        database_path = _database_path(conn)
        source_rows = conn.execute(
            """
            SELECT username, title, subscribers, status, score, found_via, first_seen, last_seen
            FROM sources
            ORDER BY score DESC, username ASC
            """
        ).fetchall()
    except sqlite3.Error as exc:
        location = f" {database_path}" if database_path else ""
        raise ExportError(f"cannot read export database{location}: {exc}") from exc

    lead_rows = conn.execute(
        """
        SELECT l.key, l.type, l.handle, l.url, l.score, l.status, l.keywords, l.geo_tags,
               l.strength, l.mentions, l.first_seen, l.last_seen, l.context,
               COALESCE(s.username, '') AS first_source
        FROM leads AS l
        LEFT JOIN sources AS s ON s.id = l.first_source_id
        ORDER BY l.score DESC, l.key ASC
        """
    ).fetchall()
    return source_rows, lead_rows


def _strip_leading_whitespace_and_controls(value: str) -> str:
    index = 0
    while index < len(value):
        char = value[index]
        if not char.isspace() and unicodedata.category(char) != "Cc":
            break
        index += 1
    return value[index:]


def _cell(value: object, *, score: bool = False) -> str:
    if value is None:
        return ""
    if score:
        value = round(value, 2)
    text = _strip_leading_whitespace_and_controls(str(value))
    if text and text[0] in _DANGEROUS_FIRST_CHARACTERS:
        return "'" + text
    return text


def _serialize_source(row: tuple) -> list[str]:
    username, title, subscribers, status, score, found_via, first_seen, last_seen = row
    return [
        _cell(username),
        _cell(title),
        _cell(subscribers),
        _cell(status),
        _cell(score, score=True),
        _cell(found_via),
        _cell(first_seen),
        _cell(last_seen),
    ]


def _serialize_lead(row: tuple) -> list[str]:
    (
        key,
        lead_type,
        handle,
        url,
        score,
        status,
        keywords,
        geo_tags,
        strength,
        mentions,
        first_seen,
        last_seen,
        context,
        first_source,
    ) = row
    return [
        _cell(key),
        _cell(lead_type),
        _cell(handle),
        _cell(url),
        _cell(score, score=True),
        _cell(status),
        _cell(keywords),
        _cell(geo_tags),
        _cell(strength),
        _cell(mentions),
        _cell(first_seen),
        _cell(last_seen),
        _cell(context),
        _cell(first_source),
    ]


def _write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(
                handle,
                delimiter=";",
                quoting=csv.QUOTE_MINIMAL,
                lineterminator="\r\n",
            )
            writer.writerow(header)
            for row in rows:
                writer.writerow(row)
        os.replace(tmp_path, path)
    except OSError as exc:
        raise ExportError(f"cannot write export file {path}: {exc}") from exc


def run_export(conn: sqlite3.Connection, out_dir) -> dict:
    """Export all sources and leads; read-only for the database connection."""
    source_rows, lead_rows = _fetch_rows(conn)
    out_dir_string = os.fsdecode(os.fspath(out_dir))
    out_path = Path(out_dir_string)
    try:
        os.makedirs(out_path, exist_ok=True)
    except OSError as exc:
        raise ExportError(f"cannot create export directory {out_path}: {exc}") from exc

    _write_csv(
        out_path / "sources.csv",
        SOURCE_HEADER,
        [_serialize_source(row) for row in source_rows],
    )
    _write_csv(
        out_path / "leads.csv",
        LEAD_HEADER,
        [_serialize_lead(row) for row in lead_rows],
    )
    return {
        "sources_rows": len(source_rows),
        "leads_rows": len(lead_rows),
        "out_dir": out_dir_string,
    }


def _handle_export(args) -> int:
    conn = connect(args.db_path)
    try:
        result = run_export(conn, args.out_dir)
    finally:
        conn.close()
    print(json.dumps(result, ensure_ascii=False))
    return 0


def register(subparsers) -> None:
    """Register the ``export`` subcommand without opening databases or directories."""
    parser = subparsers.add_parser("export")
    parser.add_argument("--out-dir", default="data/export")
    parser.add_argument("--db-path", default="data/leads.db")
    parser.set_defaults(handler=_handle_export)
