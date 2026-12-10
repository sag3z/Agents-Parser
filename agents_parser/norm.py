"""Parsing and normalization of Telegram t.me/tg:// links."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from urllib.parse import parse_qsl, urlsplit


# Source: Telegram deep-link documentation at core.telegram.org/api/links —
# disallowed subdomains plus the service paths oauth and newbot from the same document.
SERVICE_WORDS = frozenset(
    {
        "addemoji",
        "addlist",
        "addstickers",
        "addstyle",
        "addtheme",
        "auction",
        "auth",
        "boost",
        "call",
        "confirmphone",
        "contact",
        "giftcode",
        "invoice",
        "joinchat",
        "login",
        "m",
        "nft",
        "proxy",
        "setlanguage",
        "share",
        "socks",
        "web",
        "a",
        "k",
        "z",
        "oauth",
        "newbot",
    }
)


@dataclass
class TmeLink:
    syntax: str
    username: str | None
    post_id: int | None
    canonical: str
    start: int | None = None
    end: int | None = None
    raw: str | None = None


def _valid_username(username: str) -> bool:
    if not re.fullmatch(r"[a-z0-9_]{5,32}", username):
        return False
    return not username[0].isdigit()


def _username_link(username: str, post_id: int | None = None) -> TmeLink | None:
    username = username.lower()
    if username in SERVICE_WORDS or not _valid_username(username):
        return None
    canonical = f"t.me/{username}" if post_id is None else f"t.me/{username}/{post_id}"
    syntax = "username_link" if post_id is None else "post_link"
    return TmeLink(syntax=syntax, username=username, post_id=post_id, canonical=canonical)


def _invite_link(invite_hash: str) -> TmeLink | None:
    if not invite_hash:
        return None
    return TmeLink(
        syntax="invite",
        username=None,
        post_id=None,
        canonical=f"t.me/+{invite_hash}",
    )


def _private_link(channel: str, post: str | None = None) -> TmeLink | None:
    if not channel.isdigit() or (post is not None and not post.isdigit()):
        return None
    post_id = int(post) if post is not None else None
    canonical = f"t.me/c/{channel}" if post is None else f"t.me/c/{channel}/{post_id}"
    return TmeLink(
        syntax="private_c",
        username=None,
        post_id=post_id,
        canonical=canonical,
    )


def _service_link(segments: list[str]) -> TmeLink:
    canonical_path = "/".join([segments[0].lower(), *segments[1:]])
    return TmeLink(
        syntax="service",
        username=None,
        post_id=None,
        canonical=f"t.me/{canonical_path}",
    )


def _parse_tg(candidate: str) -> TmeLink | None:
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return None
    action = parts.netloc.lower()
    if parts.path not in ("", "/"):
        return None
    params = dict(parse_qsl(parts.query, keep_blank_values=True))

    if action == "resolve":
        domain = params.get("domain")
        if not domain:
            return None
        post = params.get("post")
        if post is None:
            return _username_link(domain)
        if not post.isdigit():
            return None
        return _username_link(domain, int(post))

    if action == "join":
        return _invite_link(params.get("invite", ""))

    if action == "privatepost":
        channel = params.get("channel", "")
        post = params.get("post", "")
        if not channel or not post:
            return None
        return _private_link(channel, post)

    return None


def _split_web_candidate(candidate: str) -> list[str] | None:
    if any(ch.isspace() for ch in candidate):
        return None
    lowered = candidate.lower()
    if "://" in candidate:
        if not lowered.startswith(("http://", "https://")):
            return None
        split_input = candidate
    elif candidate.startswith("//"):
        split_input = candidate
    else:
        split_input = "//" + candidate

    try:
        parts = urlsplit(split_input)
        # Accessing port validates it; explicit ports are outside the accepted link forms.
        port = parts.port
    except ValueError:
        return None
    if parts.scheme and parts.scheme.lower() not in ("http", "https"):
        return None
    if port is not None or "@" in parts.netloc:
        return None

    host = parts.hostname
    if host is None:
        return None
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    if host not in ("t.me", "telegram.me"):
        return None

    path = parts.path
    while path.endswith("/") and path != "/":
        path = path[:-1]
    if path in ("", "/"):
        return []
    raw_segments = path[1:].split("/") if path.startswith("/") else path.split("/")
    if any(segment == "" for segment in raw_segments):
        return None
    return raw_segments


def _parse_web(candidate: str) -> TmeLink | None:
    segments = _split_web_candidate(candidate)
    if not segments:
        return None

    first = segments[0]
    first_lower = first.lower()

    # Invite forms deliberately precede service words: t.me/joinchat/<hash> is a legacy invite.
    if len(segments) == 1 and first.startswith("+") and len(first) > 1:
        return _invite_link(first[1:])
    if first_lower == "joinchat" and len(segments) == 2 and segments[1]:
        return _invite_link(segments[1])

    if first_lower in SERVICE_WORDS:
        return _service_link(segments)

    if first_lower == "c":
        if len(segments) == 2:
            return _private_link(segments[1])
        if len(segments) == 3:
            return _private_link(segments[1], segments[2])
        return None

    rest = segments
    if first_lower == "s":
        if len(segments) < 2:
            return None
        rest = segments[1:]

    if len(rest) == 1:
        return _username_link(rest[0])
    if len(rest) == 2 and rest[1].isdigit():
        return _username_link(rest[0], int(rest[1]))
    return None


def parse_tme_link(s: str) -> TmeLink | None:
    """Parse one candidate link string; arbitrary text belongs to extract_tme_links."""
    if not isinstance(s, str):
        return None
    candidate = s.strip()
    if not candidate:
        return None
    lowered = candidate.lower()
    if lowered.startswith("tg://"):
        return _parse_tg(candidate)
    if candidate.startswith("@"):
        return _username_link(candidate[1:])
    return _parse_web(candidate)


_CANDIDATE_RE = re.compile(
    r"""
    (?:
        (?<![\w.-])tg://[^\s<>"']+
        |
        (?<![\w.-])(?:(?:https?://)|//)?(?:www\.)?(?:t\.me|telegram\.me)(?:/[^\s<>"']*)?
        |
        (?<![A-Za-z0-9_])@[A-Za-z0-9_]+
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)

_TRAILING_PUNCTUATION = ",.;:!?)]}'»"


def extract_tme_links(text: str) -> list[TmeLink]:
    """Extract valid links from arbitrary text, deduplicated by canonical form."""
    results: list[TmeLink] = []
    seen_canonical: set[str] = set()
    for match in _CANDIDATE_RE.finditer(text):
        start, end = match.span()
        while end > start and text[end - 1] in _TRAILING_PUNCTUATION:
            end -= 1
        if end <= start:
            continue
        raw = text[start:end]
        parsed = parse_tme_link(raw)
        if parsed is None or parsed.canonical in seen_canonical:
            continue
        seen_canonical.add(parsed.canonical)
        results.append(replace(parsed, start=start, end=end, raw=raw))
    return results


def match_keywords(text: str, keywords: list[str]) -> list[str]:
    """Return keywords matching whole words/phrases, case-insensitively, in input order."""
    folded_text = text.casefold()
    matched: list[str] = []
    seen: set[str] = set()
    for keyword in keywords:
        folded = keyword.casefold()
        if not folded or folded in seen:
            continue
        pattern = r"\b" + re.escape(folded) + r"\b"
        if re.search(pattern, folded_text):
            matched.append(keyword)
            seen.add(folded)
    return matched
