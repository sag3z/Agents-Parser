"""Local evidence store and repeatable CSV projections."""

from __future__ import annotations

import csv
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .classifier import classify, has_adjacent_contact_cta
from .sources import Batch, mentions


def open_store(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS sources (
                username TEXT PRIMARY KEY, found_via TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'unknown', checked_at TEXT
            );
            CREATE TABLE IF NOT EXISTS observations (
                source TEXT NOT NULL REFERENCES sources(username), post_id INTEGER NOT NULL,
                text TEXT NOT NULL, published_at TEXT, first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL, PRIMARY KEY (source, post_id)
            );
        """)
    except BaseException:
        conn.close()
        raise
    return closing(conn)


def pending(conn, limit: int) -> list[str]:
    rows = conn.execute("SELECT username FROM sources ORDER BY checked_at, username LIMIT ?", (limit,))
    return [name for (name,) in rows]


def _add_source(conn, name: str, via: str) -> None:
    conn.execute("INSERT OR IGNORE INTO sources(username, found_via) VALUES (?, ?)", (name, via))


def store_batch(conn, batch: Batch, *, source: str | None = None, via: str = "search") -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    with conn:
        if source is not None:
            _add_source(conn, source, via)
            conn.execute("UPDATE sources SET status=?, checked_at=? WHERE username=?", (batch.status, now, source))
        for candidate in batch.discoveries:
            _add_source(conn, candidate, f"from:{source}" if source is not None else via)
        for observation in batch.observations:
            _add_source(conn, observation.source, via)
            conn.execute("""
                INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, post_id) DO UPDATE SET
                    text=excluded.text, published_at=excluded.published_at, last_seen=excluded.last_seen
                WHERE NOT ?
            """, (observation.source, observation.post_id, observation.text, observation.published_at,
                  now, now, observation.from_forward))
            for candidate, _, _ in mentions(observation.text):
                _add_source(conn, candidate, f"mention:{observation.source}")


def _contacts(source: str, text: str, role: str):
    yield source
    found = {source}
    for candidate, start, end in mentions(text):
        if candidate in found or candidate.endswith("bot"):
            continue
        prefix = text[max(0, start - 100):start]
        if not has_adjacent_contact_cta(prefix):
            continue
        nearby_role = classify(prefix + text[start:end + 60]).role
        if nearby_role in (role, "other"):
            found.add(candidate)
            yield candidate


HEADER = ("contact", "role", "score", "geo_signals", "language_guess", "first_seen_utc", "last_seen_utc",
          "source", "evidence_url", "published_at", "reasons", "evidence")


def lead_rows(conn) -> dict[str, list[tuple]]:
    rows = {"cashier": [], "recruiter": []}
    records = {}
    for source, post_id, text, published, first, last in conn.execute("""
        SELECT source, post_id, text, published_at, first_seen, last_seen
        FROM observations ORDER BY source, post_id
    """):
        result = classify(text)
        if result.role not in rows:
            continue
        key = (result.score, published or "", last, source, post_id)
        for candidate in _contacts(source, text, result.role):
            identity = (result.role, candidate)
            previous = records.get(identity)
            if previous is None:
                records[identity] = (key, source, post_id, text, published, result, first, last)
            else:
                best = (key, source, post_id, text, published, result) if key > previous[0] else previous[:6]
                records[identity] = (*best, min(first, previous[6]), max(last, previous[7]))

    for (role, candidate), (_, source, post_id, text, published, result, first, last) in records.items():
        evidence = f"https://t.me/{source}" + (f"/{post_id}" if post_id else "")
        rows[role].append((
            f"https://t.me/{candidate}", result.role, result.score, ",".join(result.geo), result.language,
            first, last, source, evidence, published or "", ",".join(result.reasons), text[:500],
        ))
    for role_rows in rows.values():
        role_rows.sort(key=lambda row: (-row[2], row[0]))
    return rows


def _csv_cell(value):
    if not isinstance(value, str):
        return value
    trimmed = value.lstrip()
    for char in trimmed:
        if not (char.isspace() or ord(char) < 32 or char == "\ufeff"):
            if char in "=+-@＝＋－＠":
                return "'" + value
            break
    if value.startswith(("\r", "\n", "\t")):
        return "'" + value
    return value


def export(conn, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    rows = lead_rows(conn)
    for role, data in rows.items():
        dest = out / f"{role}s.csv"
        with NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=out, delete=False) as handle:
            temp = Path(handle.name)
            try:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow(HEADER)
                writer.writerows(tuple(map(_csv_cell, row)) for row in data)
            except BaseException:
                handle.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)
    return {role: len(data) for role, data in rows.items()}
