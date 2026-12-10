"""Parser and DB runner for public t.me/s channel pages.

Only the newest visible posts are available without pagination (about twenty in
the observed markup); older channel history can be paged with ``?before=`` only
within the caller-provided page budget. Chat history is not available without a
Telegram account. Redirected sources are intentionally not followed, so they are
re-requested on every run within the fetcher budget; this is the accepted v1
cost of treating redirect as "not a broadcast channel" rather than dead.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import TypedDict
from urllib.parse import urlsplit

from .db import connect, set_source_status, upsert_posts, upsert_source
from .fetch import Fetcher
from .norm import parse_tme_link


transport_factory = None
sleeper_factory = None


class PostDict(TypedDict):
    post_id: int
    date: str | None
    text: str
    views: int | None


@dataclass
class ChannelPage:
    title: str | None
    description: str | None
    subscribers: int | None
    posts: list[PostDict]
    not_found: bool
    skipped_no_id: int = 0
    skipped_bad_markup: int = 0


class _Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str | None], parent: "_Node | None"):
        self.tag = tag
        self.attrs = attrs
        self.children: list[_Node | str] = []
        self.parent = parent

    def has_class(self, token: str) -> bool:
        return token in (self.attrs.get("class") or "").split()

    def iter_descendants(self):
        for child in self.children:
            if isinstance(child, _Node):
                yield child
                yield from child.iter_descendants()

    def element_children(self) -> list["_Node"]:
        return [child for child in self.children if isinstance(child, _Node)]


_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("", {}, None)
        self._stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag.lower(), dict(attrs), self._stack[-1])
        self._stack[-1].children.append(node)
        if node.tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = _Node(tag.lower(), dict(attrs), self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                break

    def handle_data(self, data):
        self._stack[-1].children.append(data)


def _parse_html(html: str) -> _Node:
    parser = _TreeBuilder()
    parser.feed(html)
    parser.close()
    return parser.root


def _iter_all(node: _Node):
    yield node
    yield from node.iter_descendants()


def _first_with_class(node: _Node, token: str) -> _Node | None:
    for candidate in _iter_all(node):
        if candidate.has_class(token):
            return candidate
    return None


def _visible_text(node: _Node) -> str:
    parts: list[str] = []

    def walk(item: _Node | str) -> None:
        if isinstance(item, str):
            parts.append(item)
            return
        if item.tag == "br":
            parts.append(" ")
            return
        for child in item.children:
            walk(child)

    for child in node.children:
        walk(child)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _is_telegram_href(href: str | None) -> bool:
    if not href:
        return False
    value = href.strip()
    if not value:
        return False
    if value.lower().startswith("tg://"):
        return True
    probe = value if "://" in value or value.startswith("//") else "//" + value
    try:
        parts = urlsplit(probe)
        host = parts.hostname
    except ValueError:
        return False
    if host is None:
        return False
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    return host in ("t.me", "telegram.me")


def _is_self_post_href(href: str | None, username: str | None, post_id: int | None) -> bool:
    if not href or not username or post_id is None:
        return False
    parsed = parse_tme_link(href)
    return (
        parsed is not None
        and parsed.syntax == "post_link"
        and parsed.username == username.lower()
        and parsed.post_id == post_id
    )


def _textify_children(node: _Node, username: str | None, post_id: int | None) -> str:
    def render(item: _Node | str) -> str:
        if isinstance(item, str):
            return item
        if item.tag == "br":
            return "\n"
        if item.tag == "a":
            visible = "".join(render(child) for child in item.children)
            href = item.attrs.get("href")
            if (
                _is_telegram_href(href)
                and not _is_self_post_href(href, username, post_id)
                and href is not None
                and href not in visible
            ):
                return f"{visible} {href} "
            return visible
        return "".join(render(child) for child in item.children)

    return "".join(render(child) for child in node.children)


def _has_ancestor_class(node: _Node, token: str) -> bool:
    parent = node.parent
    while parent is not None:
        if parent.has_class(token):
            return True
        parent = parent.parent
    return False


def _direct_bubbles(post: _Node) -> list[_Node]:
    return [
        child
        for child in post.element_children()
        if child.tag == "div" and child.has_class("tgme_widget_message_bubble")
    ]


def _text_candidates(post: _Node) -> list[_Node]:
    candidates: list[_Node] = []
    for bubble in _direct_bubbles(post):
        for node in bubble.iter_descendants():
            if (
                node.tag == "div"
                and node.has_class("tgme_widget_message_text")
                and node.has_class("js-message_text")
                and not _has_ancestor_class(node, "tgme_widget_message_reply")
            ):
                candidates.append(node)
    return candidates


def _strict_grouped_wrapper(outer: _Node, inner: _Node) -> bool:
    element_children = outer.element_children()
    direct_text = [child for child in outer.children if isinstance(child, str)]
    return (
        inner.parent is outer
        and len(element_children) == 1
        and element_children[0] is inner
        and all(not text.strip() for text in direct_text)
    )


def _canonical_text_node(candidates: list[_Node]) -> tuple[_Node | None, bool]:
    if not candidates:
        return None, True
    if len(candidates) == 1:
        return candidates[0], True
    if len(candidates) == 2:
        first, second = candidates
        if _strict_grouped_wrapper(first, second):
            return second, True
        if _strict_grouped_wrapper(second, first):
            return first, True
    return None, False


def _parse_compact_count(raw: str | None) -> int | None:
    if raw is None:
        return None
    match = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*([KkMm])?", raw)
    if match is None:
        return None
    number_text, suffix = match.groups()
    if suffix is None:
        if re.fullmatch(r"\d+", number_text):
            return int(number_text)
        return int(float(number_text.replace(",", ".")))
    number = float(number_text.replace(",", "."))
    multiplier = 1000 if suffix in ("K", "k") else 1_000_000
    return int(number * multiplier)


def _parse_data_post(value: str | None) -> tuple[str | None, int | None]:
    if not value:
        return None, None
    username, separator, raw_post_id = value.rpartition("/")
    if not separator or not username or not raw_post_id.isdigit():
        return username or None, None
    return username, int(raw_post_id)


def _post_date(post: _Node) -> str | None:
    for node in _iter_all(post):
        if node.has_class("tgme_widget_message_date"):
            candidates = [node] if node.tag == "time" else []
            candidates.extend(descendant for descendant in node.iter_descendants() if descendant.tag == "time")
            for time_node in candidates:
                value = time_node.attrs.get("datetime")
                if value:
                    return value.strip()
    return None


def _post_views(post: _Node) -> int | None:
    for node in _iter_all(post):
        if node.has_class("tgme_widget_message_views"):
            return _parse_compact_count(_visible_text(node))
    return None


def _append_lines(base: str, lines: list[str]) -> str:
    text = base
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if text and not text.endswith("\n"):
            text += "\n"
        text += line
    return text.strip()


def _inline_button_lines(post: _Node, username: str | None, post_id: int | None) -> list[str]:
    lines: list[str] = []
    for node in _iter_all(post):
        if node.tag != "a" or not node.has_class("tgme_widget_message_inline_button"):
            continue
        if _has_ancestor_class(node, "tgme_widget_message_reply"):
            continue
        if not _has_ancestor_class(node, "tgme_widget_message_inline_keyboard"):
            continue
        href = node.attrs.get("href")
        visible = _visible_text(node)
        if _is_telegram_href(href):
            if _is_self_post_href(href, username, post_id):
                continue
            if href is not None and href not in visible:
                line = f"{visible} {href}" if visible else href
            else:
                line = visible
        else:
            line = visible
        if line:
            lines.append(line)
    return lines


def _link_preview_lines(post: _Node) -> list[str]:
    lines: list[str] = []
    for node in _iter_all(post):
        if node.tag == "a" and node.has_class("tgme_widget_message_link_preview"):
            if _has_ancestor_class(node, "tgme_widget_message_reply"):
                continue
            href = node.attrs.get("href")
            if _is_telegram_href(href) and href is not None:
                lines.append(href)
    return lines


def _forwarded_lines(post: _Node) -> list[str]:
    lines: list[str] = []
    for bubble in _direct_bubbles(post):
        for container in bubble.iter_descendants():
            if not container.has_class("tgme_widget_message_forwarded_from"):
                continue
            if _has_ancestor_class(container, "tgme_widget_message_reply"):
                continue
            for name_node in container.iter_descendants():
                if not name_node.has_class("tgme_widget_message_forwarded_from_name"):
                    continue
                href = name_node.attrs.get("href") if name_node.tag == "a" else None
                if href and _is_telegram_href(href) and _visible_text(name_node):
                    lines.append(href)
                break
            break
    return lines


def _parse_post(post: _Node) -> tuple[PostDict | None, str | None]:
    username, post_id = _parse_data_post(post.attrs.get("data-post"))
    if post_id is None:
        return None, "no_id"

    text_node, valid_markup = _canonical_text_node(_text_candidates(post))
    if not valid_markup:
        return None, "bad_markup"

    base_text = ""
    if text_node is not None:
        base_text = _textify_children(text_node, username, post_id)

    lines = _inline_button_lines(post, username, post_id)
    lines.extend(_link_preview_lines(post))
    lines.extend(_forwarded_lines(post))
    text = _append_lines(base_text, lines)

    return {
        "post_id": post_id,
        "date": _post_date(post),
        "text": text,
        "views": _post_views(post),
    }, None


def _parse_title(root: _Node) -> str | None:
    container = _first_with_class(root, "tgme_channel_info_header_title")
    if container is None:
        return None
    target = None
    if container.tag == "span":
        target = container
    else:
        for node in container.iter_descendants():
            if node.tag == "span":
                target = node
                break
    if target is None:
        target = container
    title = _visible_text(target)
    return title if title else None


def _parse_subscribers(root: _Node) -> int | None:
    for counter in _iter_all(root):
        if not counter.has_class("tgme_channel_info_counter"):
            continue
        value_node = _first_with_class(counter, "counter_value")
        type_node = _first_with_class(counter, "counter_type")
        if value_node is None or type_node is None:
            continue
        if _visible_text(type_node).casefold() in ("subscriber", "subscribers"):
            return _parse_compact_count(_visible_text(value_node))
    return None


def parse_channel_page(html: str) -> ChannelPage:
    """Parse one public channel page without any network access."""
    root = _parse_html(html)
    channel_markers = (
        "tgme_channel_info",
        "tgme_channel_info_header",
        "tgme_channel_history",
    )
    not_found = not any(_first_with_class(root, marker) is not None for marker in channel_markers)

    description = None
    description_node = _first_with_class(root, "tgme_channel_info_description")
    if description_node is not None:
        description = _textify_children(description_node, None, None).strip()

    posts: list[PostDict] = []
    skipped_no_id = 0
    skipped_bad_markup = 0
    for post_node in _iter_all(root):
        if post_node is root or post_node.tag != "div" or not post_node.has_class("tgme_widget_message"):
            continue
        post, skip_reason = _parse_post(post_node)
        if skip_reason == "no_id":
            skipped_no_id += 1
        elif skip_reason == "bad_markup":
            skipped_bad_markup += 1
        elif post is not None:
            posts.append(post)

    return ChannelPage(
        title=_parse_title(root),
        description=description,
        subscribers=_parse_subscribers(root),
        posts=posts,
        not_found=not_found,
        skipped_no_id=skipped_no_id,
        skipped_bad_markup=skipped_bad_markup,
    )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _real_request_count(conn) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) FROM fetch_log
        WHERE outcome NOT IN ('refused_blocked', 'refused_budget')
        """
    ).fetchone()
    return int(row[0])


def _empty_skipped() -> dict[str, int]:
    return {
        "redirect": 0,
        "http_error_transient": 0,
        "network_error": 0,
        "captcha": 0,
        "refused_blocked": 0,
        "refused_budget": 0,
        "bad_markup_posts": 0,
        "no_id_posts": 0,
    }


def run_parse(conn, fetcher, source_limit=None, max_pages=1) -> dict:
    """Fetch and parse candidate/verified channel sources with an injected fetcher."""
    requests_before = _real_request_count(conn)
    skipped = _empty_skipped()
    sources_ok = 0
    dead = 0
    posts_new = 0

    query = (
        "SELECT username FROM sources "
        "WHERE status IN ('candidate','verified') "
        "ORDER BY score DESC, username ASC"
    )
    params: tuple[object, ...] = ()
    if source_limit is not None:
        query += " LIMIT ?"
        params = (int(source_limit),)
    usernames = [row[0] for row in conn.execute(query, params).fetchall()]

    for username in usernames:
        base_url = f"https://t.me/s/{username}"
        first_page: ChannelPage | None = None
        merged_posts: list[PostDict] = []
        previous_min_post_id: int | None = None
        source_dead_counted = False

        for page_number in range(1, int(max_pages) + 1):
            if page_number == 1:
                url = base_url
            else:
                url = f"{base_url}?before={previous_min_post_id}"
            fetched = fetcher.get(url)

            if fetched.outcome != "ok":
                if fetched.outcome == "http_error":
                    if fetched.status == 404:
                        if not source_dead_counted:
                            set_source_status(conn, username, "dead")
                            dead += 1
                            source_dead_counted = True
                    else:
                        skipped["http_error_transient"] += 1
                elif fetched.outcome in (
                    "redirect",
                    "network_error",
                    "captcha",
                    "refused_blocked",
                    "refused_budget",
                ):
                    skipped[fetched.outcome] += 1
                break

            page = parse_channel_page(fetched.body.decode("utf-8", errors="replace"))
            skipped["bad_markup_posts"] += page.skipped_bad_markup
            skipped["no_id_posts"] += page.skipped_no_id

            if page.not_found:
                if page_number == 1 and not source_dead_counted:
                    set_source_status(conn, username, "dead")
                    dead += 1
                break

            if page_number == 1:
                first_page = page
            merged_posts.extend(page.posts)

            if not page.posts:
                break
            current_min_post_id = min(post["post_id"] for post in page.posts)
            if previous_min_post_id is not None and current_min_post_id >= previous_min_post_id:
                break
            previous_min_post_id = current_min_post_id

        if first_page is not None:
            source_id = upsert_source(
                conn,
                username=username,
                url=f"https://t.me/{username}",
                title=first_page.title,
                subscribers=first_page.subscribers,
                description=first_page.description,
                now=_utcnow(),
            )
            posts_new += upsert_posts(conn, source_id, merged_posts, _utcnow())
            sources_ok += 1

    return {
        "sources_ok": sources_ok,
        "dead": dead,
        "posts_new": posts_new,
        "requests": _real_request_count(conn) - requests_before,
        "skipped": skipped,
    }


def _handle_parse(args) -> int:
    conn = connect(args.db_path)
    fetcher = None
    try:
        transport = transport_factory() if transport_factory is not None else None
        sleeper = sleeper_factory() if sleeper_factory is not None else None
        fetcher = Fetcher(args.db_path, transport=transport, sleeper=sleeper)
        result = run_parse(
            conn,
            fetcher,
            source_limit=args.limit,
            max_pages=args.max_pages,
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    finally:
        if fetcher is not None:
            fetcher.close()
        conn.close()


def register(subparsers) -> None:
    """Register the parse subcommand without opening the DB or creating a Fetcher."""
    parser = subparsers.add_parser("parse")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--max-pages", type=int, default=1)
    parser.add_argument("--db-path", default="data/leads.db")
    parser.set_defaults(handler=_handle_parse)
