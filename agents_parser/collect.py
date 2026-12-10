"""Depth-0 collection of Telegram source candidates.

The collector deliberately does not enrich candidates with extra requests: a
candidate is written only with data already present on the page that discovered
it, and later parse stages own any deeper enrichment. v1 also does not decide
whether a username is a channel, group, user or bot; ``bot``-suffixed names are
ordinary candidates and final type discrimination is downstream parsing work.
Invite links are counted and skipped because without an account they cannot be
expanded to a username and therefore cannot be represented in
``sources.username NOT NULL``.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .db import connect, init_db, upsert_source
from .fetch import Fetcher
from .norm import SERVICE_WORDS, extract_tme_links, parse_tme_link
from .tlgrm import (
    _first_with_class,
    _has_class,
    _iter_nodes,
    _parse_html,
    _text_content,
    parse_tlgrm_category,
)


transport_factory = None
sleeper_factory = None

_TLGRM_CATEGORIES = ("crypto", "finance", "gaming")
_BARE_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{5,32}$")
_COMPACT_COUNT_RE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*([KkMm])?$")
_REAL_REQUESTS_SQL = (
    "SELECT COUNT(*) FROM fetch_log "
    "WHERE outcome NOT IN ('refused_budget','refused_blocked')"
)


def _now():
    return datetime.now(timezone.utc)


def _bare_username(line: str) -> str | None:
    if not _BARE_USERNAME_RE.fullmatch(line):
        return None
    username = line.lower()
    if username in SERVICE_WORDS or username[0].isdigit():
        return None
    return username


def _seed_username(line: str) -> str | None:
    bare = _bare_username(line)
    if bare is not None:
        return bare
    parsed = parse_tme_link(line)
    if parsed is not None and parsed.syntax in ("username_link", "post_link"):
        return parsed.username
    return None


def _seed_path(seed_file) -> Path:
    if seed_file is None:
        return Path(__file__).with_name("seeds_default.txt")
    return Path(seed_file)


def _read_seed_lines(seed_file, limit: int | None) -> list[str]:
    lines: list[str] = []
    with open(_seed_path(seed_file), encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            lines.append(line)
    if limit is not None:
        lines = lines[: max(0, limit)]
    return lines


def _parse_compact_count(text: str | None) -> int | None:
    if not text:
        return None
    match = _COMPACT_COUNT_RE.fullmatch(" ".join(text.split()))
    if not match:
        return None
    number = float(match.group(1).replace(",", "."))
    multiplier = 1
    suffix = match.group(2)
    if suffix in ("K", "k"):
        multiplier = 1_000
    elif suffix in ("M", "m"):
        multiplier = 1_000_000
    return int(number * multiplier)


def _inside_class(node, class_name: str) -> bool:
    current = node
    while current is not None:
        if _has_class(current, class_name):
            return True
        current = current.parent
    return False


def _element_children(node) -> list:
    return [child for child in node.children if not isinstance(child, str)]


def _direct_bubbles(post) -> list:
    return [
        child
        for child in _element_children(post)
        if child.tag == "div" and _has_class(child, "tgme_widget_message_bubble")
    ]


def _is_clean_grouped_duplicate(outer, inner) -> bool:
    if inner.parent is not outer:
        return False
    element_children = _element_children(outer)
    if element_children != [inner]:
        return False
    return not any(isinstance(child, str) and child.strip() for child in outer.children)


def _own_text_nodes(post) -> list:
    candidates = []
    for bubble in _direct_bubbles(post):
        for node in _iter_nodes(bubble):
            if (
                node.tag == "div"
                and _has_class(node, "tgme_widget_message_text")
                and _has_class(node, "js-message_text")
                and not _inside_class(node, "tgme_widget_message_reply")
            ):
                candidates.append(node)
    if len(candidates) <= 1:
        return candidates
    if len(candidates) == 2:
        first, second = candidates
        if _is_clean_grouped_duplicate(first, second):
            return [second]
        if _is_clean_grouped_duplicate(second, first):
            return [first]
    # Unknown multiplicity is a markup invariant violation in recon-ext. For
    # discovery, fail closed for plain-text extraction instead of guessing.
    return []


def _post_identity(post) -> tuple[str | None, int | None]:
    data_post = post.attrs.get("data-post", "")
    username, separator, post_id = data_post.rpartition("/")
    if not separator or not post_id.isdigit():
        return None, None
    return username.lower(), int(post_id)


def _is_self_post_link(parsed, identity: tuple[str | None, int | None]) -> bool:
    username, post_id = identity
    return (
        parsed is not None
        and parsed.syntax == "post_link"
        and username is not None
        and parsed.username == username
        and parsed.post_id == post_id
    )


def _telegramish_href(href: str) -> bool:
    value = href.strip()
    lowered = value.lower()
    if lowered.startswith(("tg://", "@")):
        return True
    if lowered.startswith(("http://", "https://", "//")):
        try:
            parts = urlsplit("http:" + value if lowered.startswith("//") else value)
        except ValueError:
            return False
        host = parts.hostname.lower() if parts.hostname else None
    else:
        host = lowered.split("/", 1)[0]
    if host and host.startswith("www."):
        host = host[4:]
    return host in ("t.me", "telegram.me")


class _LinkCollector:
    def __init__(self):
        self.links = []
        self._seen: set[str] = set()

    def _add(self, parsed, raw: str) -> None:
        key = parsed.canonical if parsed is not None else "invalid:" + raw.strip()
        if key in self._seen:
            return
        self._seen.add(key)
        self.links.append(parsed)

    def add_href(self, href: str, self_identity=(None, None)) -> None:
        if not _telegramish_href(href):
            return
        parsed = parse_tme_link(href)
        if _is_self_post_link(parsed, self_identity):
            return
        self._add(parsed, href)

    def add_text(self, text: str) -> None:
        for link in extract_tme_links(text):
            self._add(link, link.raw or link.canonical)


def _iter_anchors(node):
    if node.tag == "a":
        yield node
    for descendant in _iter_nodes(node):
        if descendant.tag == "a":
            yield descendant


def _add_anchor_links(collector: _LinkCollector, container, self_identity=(None, None)) -> None:
    for anchor in _iter_anchors(container):
        href = anchor.attrs.get("href")
        if href:
            collector.add_href(href, self_identity)


def _clean_field_text(node) -> str | None:
    text = " ".join(_text_content(node).split())
    return text or None


def _channel_metadata(root) -> tuple[str | None, str | None, int | None]:
    title_node = _first_with_class(root, "tgme_channel_info_header_title")
    description_node = _first_with_class(root, "tgme_channel_info_description")
    title = _clean_field_text(title_node) if title_node is not None else None
    description = _clean_field_text(description_node) if description_node is not None else None

    subscribers = None
    for counter in _iter_nodes(root):
        if not _has_class(counter, "tgme_channel_info_counter"):
            continue
        type_node = _first_with_class(counter, "counter_type")
        value_node = _first_with_class(counter, "counter_value")
        if type_node is None or value_node is None:
            continue
        if " ".join(_text_content(type_node).split()).lower() == "subscribers":
            subscribers = _parse_compact_count(" ".join(_text_content(value_node).split()))
            break
    return title, description, subscribers


def _has_channel_bubble_structure(root) -> bool:
    return any(
        _has_class(node, "tgme_widget_message")
        and bool(node.attrs.get("data-post"))
        and bool(_direct_bubbles(node))
        for node in _iter_nodes(root)
    )


def _parse_channel_page(html: str) -> dict:
    root = _parse_html(html)
    if not _has_channel_bubble_structure(root):
        return {
            "is_channel": False,
            "title": None,
            "description": None,
            "subscribers": None,
            "links": [],
        }

    title, description, subscribers = _channel_metadata(root)
    collector = _LinkCollector()

    description_node = _first_with_class(root, "tgme_channel_info_description")
    if description_node is not None:
        _add_anchor_links(collector, description_node)
        collector.add_text(_text_content(description_node))

    for post in _iter_nodes(root):
        if not (_has_class(post, "tgme_widget_message") and post.attrs.get("data-post")):
            continue
        identity = _post_identity(post)
        _add_anchor_links(collector, post, identity)
        for text_node in _own_text_nodes(post):
            collector.add_text(_text_content(text_node))

    return {
        "is_channel": True,
        "title": title,
        "description": description,
        "subscribers": subscribers,
        "links": collector.links,
    }


def _source_exists(conn, username: str) -> bool:
    row = conn.execute("SELECT 1 FROM sources WHERE username=?", (username.lower(),)).fetchone()
    return row is not None


def _upsert_candidate(
    conn,
    *,
    username: str,
    found_via: str,
    title=None,
    subscribers=None,
    description=None,
) -> bool:
    username = username.lower()
    is_new = not _source_exists(conn, username)
    upsert_source(
        conn,
        username=username,
        url=f"https://t.me/{username}",
        title=title,
        subscribers=subscribers,
        description=description,
        found_via=found_via,
        now=_now(),
    )
    return is_new


def _record_link_candidate(conn, link, *, found_via: str, skipped: dict) -> bool:
    if link is None:
        skipped["service_or_private"] += 1
        return False
    if link.syntax in ("username_link", "post_link") and link.username:
        return _upsert_candidate(conn, username=link.username, found_via=found_via)
    if link.syntax == "invite":
        skipped["invite"] += 1
    else:
        skipped["service_or_private"] += 1
    return False


def _count_fetch_failure(outcome: str, skipped: dict) -> None:
    if outcome in (
        "redirect",
        "http_error",
        "network_error",
        "captcha",
        "refused_budget",
        "refused_blocked",
    ):
        skipped[outcome] += 1


def run(conn, fetcher, seed_file, limit=None) -> dict:
    """Collect seed, outbound and TLGRM candidates using the injected fetcher."""
    requests_before = int(conn.execute(_REAL_REQUESTS_SQL).fetchone()[0])
    skipped = {
        "redirect": 0,
        "http_error": 0,
        "network_error": 0,
        "captcha": 0,
        "refused_budget": 0,
        "refused_blocked": 0,
        "invite": 0,
        "service_or_private": 0,
        "seed_bad_lines": 0,
        "tlgrm_bad_cards": 0,
    }
    seeds_processed = 0
    seed_pages_ok = 0
    candidates_new = 0

    seed_usernames: list[str] = []
    for line in _read_seed_lines(seed_file, limit):
        username = _seed_username(line)
        if username is None:
            skipped["seed_bad_lines"] += 1
        else:
            seed_usernames.append(username)

    budget_exhausted = False
    for username in seed_usernames:
        if _upsert_candidate(conn, username=username, found_via="seed"):
            candidates_new += 1
        seeds_processed += 1

        result = fetcher.get(f"https://t.me/s/{username}")
        if result.outcome != "ok":
            _count_fetch_failure(result.outcome, skipped)
            if result.outcome == "refused_budget":
                budget_exhausted = True
                break
            continue

        html = result.body.decode("utf-8", errors="replace")
        page = _parse_channel_page(html)
        if not page["is_channel"]:
            continue
        seed_pages_ok += 1
        upsert_source(
            conn,
            username=username,
            url=f"https://t.me/{username}",
            title=page["title"],
            subscribers=page["subscribers"],
            description=page["description"],
            found_via="seed",
            now=_now(),
        )
        for link in page["links"]:
            if _record_link_candidate(
                conn,
                link,
                found_via=f"outbound:{username}",
                skipped=skipped,
            ):
                candidates_new += 1

    if not budget_exhausted:
        for category in _TLGRM_CATEGORIES:
            result = fetcher.get(f"https://tlgrm.ru/channels/{category}")
            if result.outcome != "ok":
                _count_fetch_failure(result.outcome, skipped)
                if result.outcome == "refused_budget":
                    budget_exhausted = True
                    break
                continue
            html = result.body.decode("utf-8", errors="replace")
            cards, tlgrm_counters = parse_tlgrm_category(html)
            skipped["invite"] += tlgrm_counters["skipped_invite"]
            skipped["tlgrm_bad_cards"] += tlgrm_counters["skipped_broken_no_username"]
            for card in cards:
                if _upsert_candidate(
                    conn,
                    username=card["username"],
                    found_via=f"tlgrm:{category}",
                    title=card["title"],
                    subscribers=card["subscribers"],
                    description=card["description"],
                ):
                    candidates_new += 1

    candidates_total = int(
        conn.execute("SELECT COUNT(*) FROM sources WHERE status='candidate'").fetchone()[0]
    )
    requests_after = int(conn.execute(_REAL_REQUESTS_SQL).fetchone()[0])
    return {
        "seeds_processed": seeds_processed,
        "seed_pages_ok": seed_pages_ok,
        "candidates_new": candidates_new,
        "candidates_total": candidates_total,
        "skipped": skipped,
        "requests": requests_after - requests_before,
    }


def _default_seed_file() -> Path:
    return Path(__file__).with_name("seeds_default.txt")


def _collect_command(args) -> int:
    db_path = Path(args.db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    seed_file = Path(args.seed_file) if args.seed_file else _default_seed_file()
    conn = connect(db_path)
    fetcher = None
    try:
        init_db(conn)
        transport = transport_factory() if transport_factory is not None else None
        sleeper = sleeper_factory() if sleeper_factory is not None else None
        fetcher = Fetcher(db_path, transport=transport, sleeper=sleeper)
        result = run(conn, fetcher, seed_file, limit=args.limit)
    finally:
        if fetcher is not None:
            fetcher.close()
        conn.close()
    print(json.dumps(result, ensure_ascii=False))
    return 0


def register(subparsers):
    """Register the collect subcommand without opening files, DBs or fetchers."""
    existing = getattr(subparsers, "choices", {}).get("collect")
    if existing is not None:
        return existing
    parser = subparsers.add_parser("collect")
    parser.add_argument("--seed-file", default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--db-path", default="data/leads.db")
    parser.set_defaults(handler=_collect_command)
    return parser
