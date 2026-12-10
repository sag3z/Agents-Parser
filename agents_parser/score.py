"""Deterministic heuristic scoring of sources and leads.

The same database contents plus the same ``reference_time`` always produce the same
scores.  A different ``reference_time`` can change only the freshness component of
source scores.  Anti-inflation protection is intentionally limited to the explicit
caps of the contract: keyword hits at 5, distinct leads at 20, hit count at 50,
lead strength at 10, and mentions at 20.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone

from .db import connect
from .norm import match_keywords


CASH_KEYWORDS = (
    "mobcash",
    "cash agent",
    "cash agents",
    "payment agent",
    "payment agents",
    "cashier",
    "cashiers",
    "кассир",
    "кассиры",
    "касса",
    "депозит",
    "депозиты",
    "вывод",
    "выводы",
    "пополнение",
    "пополнения",
    "выплата",
    "выплаты",
    "deposit",
    "deposits",
    "withdrawal",
    "withdrawals",
    "p2p",
    "agent program",
)

_ASIA_GEO_TAGS = frozenset({"gcash", "bkash", "nagad", "upi"})
_LATAM_GEO_TAGS = frozenset({"pix"})


def _utc_datetime(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError("reference_time must be a datetime")
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_post_date(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _freshness(conn: sqlite3.Connection, source_id: int, reference_time: datetime) -> float:
    rows = conn.execute("SELECT date FROM posts WHERE source_id=?", (source_id,)).fetchall()
    latest: datetime | None = None
    for (raw_date,) in rows:
        parsed = _parse_post_date(raw_date)
        if parsed is None or parsed > reference_time:
            continue
        if latest is None or parsed > latest:
            latest = parsed
    if latest is None:
        return 0.0

    age = reference_time - latest
    if age <= timedelta(days=7):
        return 5.0
    if age <= timedelta(days=30):
        return 3.0
    if age <= timedelta(days=90):
        return 1.0
    return 0.0


def _source_leads_part(conn: sqlite3.Connection, source_id: int) -> float:
    distinct_leads, hits_count = conn.execute(
        "SELECT COUNT(DISTINCT lead_id), COUNT(*) FROM lead_hits WHERE source_id=?",
        (source_id,),
    ).fetchone()
    return min(distinct_leads, 20) * 0.5 + min(hits_count, 50) * 0.1


def _lead_geo_bonus(geo_tags: object) -> float:
    if not isinstance(geo_tags, str):
        return 0.0
    tags = {part.strip().casefold() for part in geo_tags.split(",") if part.strip()}
    if tags & _ASIA_GEO_TAGS:
        return 3.0
    if tags & _LATAM_GEO_TAGS:
        return 2.0
    return 0.0


def run_score(conn: sqlite3.Connection, reference_time: datetime) -> dict:
    """Recalculate only the ``score`` columns and commit the update transaction."""
    reference_time = _utc_datetime(reference_time)

    sources = conn.execute(
        "SELECT id, subscribers, description FROM sources ORDER BY id"
    ).fetchall()
    for source_id, subscribers, description in sources:
        subscribers_part = 0.0
        if subscribers is not None and subscribers > 0:
            subscribers_part = math.log10(subscribers + 1) * 2.0
        keyword_hits = min(len(match_keywords(description or "", list(CASH_KEYWORDS))), 5)
        source_score = (
            subscribers_part
            + _freshness(conn, source_id, reference_time)
            + keyword_hits * 1.5
            + _source_leads_part(conn, source_id)
        )
        conn.execute("UPDATE sources SET score=? WHERE id=?", (source_score, source_id))

    leads = conn.execute(
        "SELECT id, strength, mentions, geo_tags FROM leads ORDER BY id"
    ).fetchall()
    for lead_id, strength, mentions, geo_tags in leads:
        lead_score = (
            min(strength or 0.0, 10) * 1.0
            + min(mentions or 0, 20) * 0.3
            + _lead_geo_bonus(geo_tags)
        )
        conn.execute("UPDATE leads SET score=? WHERE id=?", (lead_score, lead_id))

    conn.commit()
    return {"sources_scored": len(sources), "leads_scored": len(leads)}


def _handle_score(args) -> int:
    conn = connect(args.db_path)
    try:
        result = run_score(conn, datetime.now(timezone.utc))
    finally:
        conn.close()
    print(json.dumps(result, ensure_ascii=False))
    return 0


def register(subparsers) -> None:
    """Register the ``score`` subcommand without opening databases or files."""
    parser = subparsers.add_parser("score")
    parser.add_argument("--db-path", default="data/leads.db")
    parser.set_defaults(handler=_handle_score)
