"""Parser for TLGRM catalog category pages.

``dups_collapsed`` is deliberately not a skipped-candidate counter: a duplicate
card is collapsed into the first card for the same lowercase username rather
than rejected as a candidate.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from .norm import parse_tme_link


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


class _Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "_Node | None" = None):
        self.tag = tag
        self.attrs = attrs
        self.children: list[_Node | str] = []
        self.parent = parent


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("[document]", {})
        self._stack = [self.root]

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        clean_attrs = {str(name).lower(): (value or "") for name, value in attrs}
        node = _Node(tag, clean_attrs, self._stack[-1])
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data):
        self._stack[-1].children.append(data)


def _parse_html(html: str) -> _Node:
    parser = _TreeBuilder()
    parser.feed(html)
    parser.close()
    return parser.root


def _iter_nodes(node: _Node):
    for child in node.children:
        if isinstance(child, _Node):
            yield child
            yield from _iter_nodes(child)


def _has_class(node: _Node, class_name: str) -> bool:
    return class_name in node.attrs.get("class", "").split()


def _text_content(node: _Node) -> str:
    parts: list[str] = []

    def walk(current: _Node) -> None:
        for child in current.children:
            if isinstance(child, str):
                parts.append(child)
                continue
            if child.tag in ("script", "style"):
                continue
            if child.tag == "br":
                parts.append("\n")
            walk(child)

    walk(node)
    return "".join(parts)


def _clean_text(text: str) -> str | None:
    cleaned = " ".join(text.split())
    return cleaned or None


def _first_with_class(node: _Node, class_name: str) -> _Node | None:
    for candidate in _iter_nodes(node):
        if _has_class(candidate, class_name):
            return candidate
    return None


def _field_text(card: _Node, class_name: str) -> str | None:
    field = _first_with_class(card, class_name)
    if field is None:
        return None
    return _clean_text(_text_content(field))


def _first_href(card: _Node) -> str | None:
    if card.tag == "a" and card.attrs.get("href"):
        return card.attrs["href"].strip()
    for node in _iter_nodes(card):
        if node.tag == "a" and node.attrs.get("href"):
            return node.attrs["href"].strip()
    return None


def _internal_tlgrm_username(href: str) -> str | None:
    value = href.strip()
    if not value:
        return None
    lowered = value.lower()
    try:
        if lowered.startswith(("tlgrm.ru/", "www.tlgrm.ru/")):
            parts = urlsplit("//" + value)
        else:
            parts = urlsplit(value)
    except ValueError:
        return None

    host = parts.hostname.lower() if parts.hostname else None
    if host is not None:
        if host.startswith("www."):
            host = host[4:]
        if host != "tlgrm.ru":
            return None
    path = unquote(parts.path)
    match = re.fullmatch(r"/?channels/@([A-Za-z0-9_]{5,32})/?", path)
    if not match:
        return None
    parsed = parse_tme_link("@" + match.group(1))
    return parsed.username if parsed is not None else None


def _username_or_invite_from_href(href: str | None) -> tuple[str | None, bool]:
    """Return (lowercase username, is_invite) for the card href."""
    if not href:
        return None, False
    parsed = parse_tme_link(href)
    if parsed is not None:
        if parsed.syntax == "invite":
            return None, True
        if parsed.syntax in ("username_link", "post_link") and parsed.username:
            return parsed.username, False
    username = _internal_tlgrm_username(href)
    return username, False


def _expanded_integer(text: str | None) -> int | None:
    if not text:
        return None
    normalized = text.replace("\u00a0", " ").strip()
    compact = re.sub(r"\s+", "", normalized)
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d+", compact):
        return int(compact.replace(",", ""))
    first_number = normalized.split(maxsplit=1)[0] if normalized else ""
    first_number = first_number.replace(",", "")
    if first_number.isdigit():
        return int(first_number)
    return None


def parse_tlgrm_category(html: str) -> tuple[list[dict], dict]:
    """Parse one TLGRM category page without performing any I/O.

    The result is ``(cards, counters)``. Counters always have exactly the keys
    ``skipped_invite``, ``skipped_broken_no_username`` and ``dups_collapsed``;
    duplicate collapse is reported separately because it is a merge of repeated
    promo placement, not rejection of a candidate.
    """
    root = _parse_html(html)
    counters = {
        "skipped_invite": 0,
        "skipped_broken_no_username": 0,
        "dups_collapsed": 0,
    }
    cards: list[dict] = []
    seen_usernames: set[str] = set()

    for card in _iter_nodes(root):
        if not _has_class(card, "channel-card"):
            continue
        username, is_invite = _username_or_invite_from_href(_first_href(card))
        if is_invite:
            counters["skipped_invite"] += 1
            continue
        if username is None:
            counters["skipped_broken_no_username"] += 1
            continue
        if username in seen_usernames:
            counters["dups_collapsed"] += 1
            continue
        seen_usernames.add(username)
        cards.append(
            {
                "username": username,
                "title": _field_text(card, "channel-card__title"),
                "subscribers": _expanded_integer(_field_text(card, "channel-card__subscribers")),
                "description": _field_text(card, "channel-card__description"),
            }
        )

    return cards, counters
