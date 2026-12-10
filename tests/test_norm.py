import pytest

from agents_parser.norm import (
    SERVICE_WORDS,
    TmeLink,
    extract_tme_links,
    match_keywords,
    parse_tme_link,
)


@pytest.mark.parametrize(
    "candidate",
    [
        "t.me/validname",
        "https://t.me/validname",
        "http://t.me/validname",
        "//t.me/validname",
        "www.t.me/validname",
        "https://www.t.me/validname",
        "t.me/s/validname",
        "https://t.me/s/validname",
        "telegram.me/validname",
        "https://telegram.me/validname",
        "@validname",
        "t.me/validname/",
        "https://t.me/validname?start=x#comment",
    ],
)
def test_parse_username_link_matrix(candidate):
    result = parse_tme_link(candidate)
    assert result == TmeLink(
        syntax="username_link",
        username="validname",
        post_id=None,
        canonical="t.me/validname",
    )
    assert result.start is None
    assert result.end is None
    assert result.raw is None


@pytest.mark.parametrize(
    "candidate",
    [
        "t.me/validname/123",
        "https://t.me/validname/123",
        "//www.t.me/validname/123",
        "t.me/s/validname/123",
        "https://t.me/s/validname/123?single#comment",
        "telegram.me/validname/123/",
    ],
)
def test_parse_post_link_matrix(candidate):
    result = parse_tme_link(candidate)
    assert result is not None
    assert result.syntax == "post_link"
    assert result.username == "validname"
    assert result.post_id == 123
    assert result.canonical == "t.me/validname/123"


@pytest.mark.parametrize(
    "candidate",
    [
        "t.me/+AbC123",
        "https://t.me/+AbC123/",
        "t.me/joinchat/AbC123",
        "https://t.me/joinchat/AbC123?x=1",
        "tg://join?invite=AbC123",
    ],
)
def test_parse_invite_matrix_and_joinchat_priority(candidate):
    result = parse_tme_link(candidate)
    assert result is not None
    assert result.syntax == "invite"
    assert result.username is None
    assert result.post_id is None
    # Invite hashes are case-sensitive and are never lowercased.
    assert result.canonical == "t.me/+AbC123"


@pytest.mark.parametrize(
    ("candidate", "post_id", "canonical"),
    [
        ("t.me/c/123456", None, "t.me/c/123456"),
        ("https://t.me/c/123456/77", 77, "t.me/c/123456/77"),
        ("tg://privatepost?channel=123456&post=77", 77, "t.me/c/123456/77"),
    ],
)
def test_parse_private_channel_matrix(candidate, post_id, canonical):
    result = parse_tme_link(candidate)
    assert result is not None
    assert result.syntax == "private_c"
    assert result.username is None
    assert result.post_id == post_id
    assert result.canonical == canonical


def test_service_words_exact_set():
    assert SERVICE_WORDS == frozenset(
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


@pytest.mark.parametrize(
    "candidate",
    [
        "t.me/share",
        "t.me/share/url?x=1",
        "https://t.me/proxy?server=x",
        "t.me/oauth",
        "t.me/oauth?bot_id=1",
        "t.me/newbot/xxx",
        "t.me/joinchat",
        "t.me/joinchat/",
        "t.me/a/anything",
    ],
)
def test_parse_service_matrix(candidate):
    result = parse_tme_link(candidate)
    assert result is not None
    assert result.syntax == "service"
    assert result.username is None
    assert result.post_id is None
    assert result.canonical.startswith("t.me/")


def test_joinchat_with_hash_is_invite_not_service():
    result = parse_tme_link("t.me/joinchat/xxxx")
    assert result is not None
    assert result.syntax == "invite"


@pytest.mark.parametrize(
    ("candidate", "syntax", "username", "post_id", "canonical"),
    [
        (
            "tg://resolve?domain=somebot",
            "username_link",
            "somebot",
            None,
            "t.me/somebot",
        ),
        (
            "tg://resolve?domain=somebot&start=x",
            "username_link",
            "somebot",
            None,
            "t.me/somebot",
        ),
        (
            "tg://resolve?domain=somebot&startgroup=x&videochat=1&story=2&unknown=z",
            "username_link",
            "somebot",
            None,
            "t.me/somebot",
        ),
        (
            "tg://resolve?domain=somebot&post=123&start=x",
            "post_link",
            "somebot",
            123,
            "t.me/somebot/123",
        ),
    ],
)
def test_parse_tg_resolve_matrix(candidate, syntax, username, post_id, canonical):
    result = parse_tme_link(candidate)
    assert result is not None
    assert result.syntax == syntax
    assert result.username == username
    assert result.post_id == post_id
    assert result.canonical == canonical


@pytest.mark.parametrize(
    "candidate",
    [
        "",
        "   ",
        "t.me",
        "https://t.me",
        "t.me/",
        "username.t.me/validname",
        "telegram.dog/validname",
        "example.com/validname",
        "ftp://t.me/validname",
        "tg://contact",
        "tg://addlist?x=1",
        "tg://share?url=x",
        "tg://resolve",
        "tg://resolve?start=x",
        "tg://join",
        "tg://privatepost?channel=abc&post=1",
        "t.me/abcd",
        "t.me/" + "a" * 33,
        "t.me/1abcde",
        "t.me/invalid-name",
        "@abc",
        "@1abcde",
        "t.me/c/abc",
        "t.me/validname/abc",
        "t.me/validname/123/extra",
    ],
)
def test_parse_reject_matrix(candidate):
    assert parse_tme_link(candidate) is None


def test_parse_username_is_lowercased_and_service_is_checked_before_validation():
    result = parse_tme_link("https://t.me/ValidName")
    assert result is not None
    assert result.username == "validname"
    assert result.canonical == "t.me/validname"

    assert parse_tme_link("t.me/SHARE") is not None
    assert parse_tme_link("t.me/SHARE").syntax == "service"
    assert parse_tme_link("t.me/m") is not None
    assert parse_tme_link("t.me/m").syntax == "service"


def test_extract_positions_raw_and_tg_query_are_exact():
    text = "prefix tg://resolve?domain=somebot&start=x suffix"
    links = extract_tme_links(text)
    assert len(links) == 1
    link = links[0]
    assert link.syntax == "username_link"
    assert link.username == "somebot"
    assert link.start == text.index("tg://")
    assert link.raw == "tg://resolve?domain=somebot&start=x"
    assert link.end == link.start + len(link.raw)
    assert text[link.start : link.end] == link.raw


def test_extract_dedupes_by_canonical_in_first_occurrence_order():
    text = (
        "first @validname, then https://t.me/othervalue/123. "
        "duplicate https://www.t.me/validname?x=1; invite t.me/+AbC123! "
        "dup invite tg://join?invite=AbC123"
    )
    links = extract_tme_links(text)
    assert [link.canonical for link in links] == [
        "t.me/validname",
        "t.me/othervalue/123",
        "t.me/+AbC123",
    ]
    assert links[0].raw == "@validname"
    assert links[1].raw == "https://t.me/othervalue/123"
    assert links[2].raw == "t.me/+AbC123"


def test_extract_trailing_punctuation_is_not_part_of_link():
    text = "(see https://t.me/validname/123), or @othername: end"
    links = extract_tme_links(text)
    assert [link.canonical for link in links] == ["t.me/validname/123", "t.me/othername"]
    for link in links:
        assert text[link.start : link.end] == link.raw
        assert not link.raw.endswith(tuple(",.;:!?)]}'»"))


def test_extract_does_not_match_at_inside_email_or_word():
    assert extract_tme_links("mail user@example.com") == []
    assert extract_tme_links("x@validname") == []
    links = extract_tme_links("contact (@validname)")
    assert len(links) == 1
    assert links[0].raw == "@validname"

    # Only [A-Za-z0-9_] before @ is disqualifying; other punctuation is a boundary.
    dotted = extract_tme_links("end.@validname")
    assert len(dotted) == 1
    assert dotted[0].raw == "@validname"


def test_extract_includes_service_and_private_results_but_omits_rejects():
    text = "service t.me/share/url private t.me/c/123/4 bad t.me/1abc host username.t.me/goodname"
    links = extract_tme_links(text)
    assert [(link.syntax, link.canonical) for link in links] == [
        ("service", "t.me/share/url"),
        ("private_c", "t.me/c/123/4"),
    ]


def test_extract_handles_protocol_relative_www_and_telegram_me():
    text = "//t.me/firstone www.t.me/secondone telegram.me/thirdone"
    links = extract_tme_links(text)
    assert [link.username for link in links] == ["firstone", "secondone", "thirdone"]


def test_extract_does_not_match_host_suffix_inside_unicode_or_ascii_word():
    assert extract_tme_links("текстt.me/validname") == []
    assert extract_tme_links("wordt.me/validname") == []
    assert extract_tme_links("username.t.me/validname") == []


def test_match_keywords_word_boundary_casefold_phrases_order_and_dedup():
    assert match_keywords("management", ["agent"]) == []
    assert match_keywords("An AGENT and a cash agent", ["cash agent", "agent"]) == [
        "cash agent",
        "agent",
    ]
    assert match_keywords("cash agents", ["cash agent"]) == []
    assert match_keywords("КАССИР работает", ["кассир"]) == ["кассир"]
    assert match_keywords("agent agent", ["agent", "Agent", "agent"]) == ["agent"]
    assert match_keywords("xagent agentx", ["agent"]) == []
