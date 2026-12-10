"""Deterministic extraction of cash-agent leads from plain post text."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone

from .db import connect, insert_lead_hit, upsert_lead
from .norm import extract_tme_links, match_keywords


CASH_KEYWORDS = [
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
]

CHANNEL_MARKERS = [
    "канал",
    "канала",
    "канале",
    "channel",
    "channels",
    "subscribe",
    "subscription",
    "подписка",
    "подпишись",
    "подписаться",
]

USER_MARKERS = [
    "писать",
    "напиши",
    "написать",
    "contact",
    "контакт",
    "pm",
    "dm",
    "лс",
    "личка",
]

GEO_TAGS = {
    "gcash": "gcash",
    "bkash": "bkash",
    "nagad": "nagad",
    "upi": "upi",
    "pix": "pix",
    "usdt": "usdt",
    "bank transfer": "bank_transfer",
    "банковский перевод": "bank_transfer",
    "wire": "bank_transfer",
}


@dataclass
class LeadCand:
    type: str
    handle: str | None
    url: str
    key: str
    keywords: list[str]
    geo_tags: list[str]
    strength: int
    context: str


def _is_word_char(char: str) -> bool:
    return char == "_" or char.isalnum()


def _truncate_context(window: str, limit: int = 200) -> str:
    if len(window) <= limit:
        return window
    end = limit
    if _is_word_char(window[end - 1]) and _is_word_char(window[end]):
        boundary = None
        for index in range(end - 1, 0, -1):
            if not (_is_word_char(window[index - 1]) and _is_word_char(window[index])):
                boundary = index
                break
        if boundary is None:
            return ""
        end = boundary
    return window[:end].rstrip()


def _contact_window(text: str, start: int, end: int) -> str:
    return text[max(0, start - 120) : min(len(text), end + 120)]


def _geo_tags(window: str) -> list[str]:
    tags: list[str] = []
    for marker, canonical in GEO_TAGS.items():
        if match_keywords(window, [marker]) and canonical not in tags:
            tags.append(canonical)
    return tags


def _classify(link, window: str) -> str:
    if link.syntax == "invite":
        return "invite"
    if link.username is not None and link.username.endswith("bot"):
        return "bot"
    if match_keywords(window, CHANNEL_MARKERS):
        return "channel"
    if match_keywords(window, USER_MARKERS):
        return "user"
    return "link"


def extract_leads(text: str) -> list[LeadCand]:
    """Extract lead candidates from plain text; HTML is intentionally out of scope."""
    leads: list[LeadCand] = []
    for link in extract_tme_links(text):
        if link.syntax not in ("username_link", "post_link", "invite"):
            continue
        if link.start is None or link.end is None:
            continue
        window = _contact_window(text, link.start, link.end)
        keywords = match_keywords(window, CASH_KEYWORDS)
        if not keywords:
            continue
        geo_tags = _geo_tags(window)
        lead_type = _classify(link, window)
        if link.syntax == "invite":
            invite_hash = link.canonical.removeprefix("t.me/+")
            key = f"i:{invite_hash}"
            handle = None
        else:
            key = f"u:{link.username}"
            handle = f"@{link.username}"
        leads.append(
            LeadCand(
                type=lead_type,
                handle=handle,
                url=link.canonical,
                key=key,
                keywords=keywords,
                geo_tags=geo_tags,
                strength=len(keywords) + (1 if geo_tags else 0),
                context=_truncate_context(window),
            )
        )
    return leads


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def run_extract(conn) -> dict:
    """Extract leads from source descriptions and posts in deterministic order."""
    now = _utcnow()
    leads_new = 0
    hits_new = 0
    texts_processed = 0

    sources = conn.execute("SELECT id, description FROM sources ORDER BY id ASC").fetchall()
    for source_id, description in sources:
        texts: list[tuple[str, str]] = []
        if description is not None:
            texts.append(("desc", description))
        posts = conn.execute(
            "SELECT post_id, text FROM posts WHERE source_id=? ORDER BY post_id ASC",
            (source_id,),
        ).fetchall()
        for post_id, text in posts:
            texts.append((str(post_id), text or ""))

        for post_key, text in texts:
            texts_processed += 1
            for candidate in extract_leads(text):
                exists = conn.execute("SELECT 1 FROM leads WHERE key=?", (candidate.key,)).fetchone() is not None
                lead_id = upsert_lead(
                    conn,
                    key=candidate.key,
                    type=candidate.type,
                    handle=candidate.handle,
                    url=candidate.url,
                    first_source_id=source_id,
                    keywords=",".join(candidate.keywords),
                    geo_tags=",".join(candidate.geo_tags),
                    strength=candidate.strength,
                    context=candidate.context,
                    now=now,
                )
                if not exists:
                    leads_new += 1
                if insert_lead_hit(
                    conn,
                    lead_id=lead_id,
                    source_id=source_id,
                    post_key=post_key,
                    now=now,
                ):
                    hits_new += 1

    return {"leads_new": leads_new, "hits_new": hits_new, "texts_processed": texts_processed}


def _handle_extract(args) -> int:
    conn = connect(args.db_path)
    try:
        result = run_extract(conn)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    finally:
        conn.close()


def register(subparsers) -> None:
    """Register the extract subcommand without opening the DB."""
    parser = subparsers.add_parser("extract")
    parser.add_argument("--db-path", default="data/leads.db")
    parser.set_defaults(handler=_handle_extract)
