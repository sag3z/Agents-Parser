import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agents_parser import channel, db
from agents_parser.fetch import FetchResult, Fetcher


FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


def fixture_text(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "leads.db")
    db.init_db(connection)
    yield connection
    connection.close()


def add_source(connection, username, *, score=0.0, status="candidate"):
    source_id = db.upsert_source(
        connection,
        username=username,
        url=f"https://t.me/{username}",
        now=NOW,
    )
    if score:
        connection.execute("UPDATE sources SET score=? WHERE id=?", (score, source_id))
    if status != "candidate":
        db.set_source_status(connection, username, status)
    connection.commit()
    return source_id


class MappingTransport:
    def __init__(self, responses):
        self.responses = dict(responses)
        self.urls = []

    def __call__(self, url, *, connect_timeout, read_timeout, max_bytes, user_agent):
        self.urls.append(url)
        response = self.responses[url]
        if isinstance(response, BaseException):
            raise response
        status, headers, body = response
        if isinstance(body, str):
            body = body.encode("utf-8")
        return status, headers, body


class StubFetcher:
    def __init__(self, result):
        self.result = result
        self.urls = []

    def get(self, url):
        self.urls.append(url)
        return self.result


def make_fetcher(db_path, transport):
    return Fetcher(
        db_path,
        min_interval_sec=0,
        transport=transport,
        sleeper=lambda seconds: None,
    )


def result(outcome, *, status=0, body=b"", location=None):
    return FetchResult(status=status, body=body, outcome=outcome, error=None, location=location)


def test_parse_channel_page_basic_markup_entities_links_and_reply_exclusion():
    page = channel.parse_channel_page(fixture_text("channel_basic.html"))

    assert page.title == "Cash Source"
    assert page.subscribers == 12300
    assert page.not_found is False
    assert page.skipped_no_id == 0
    assert page.skipped_bad_markup == 0
    assert page.description is not None
    assert page.description.startswith("Channel cash agent description\n")
    assert "desc contact https://t.me/descagent" in page.description
    assert "&amp; more" in page.description
    assert "&amp;amp;" not in page.description

    assert [post["post_id"] for post in page.posts] == [101, 102, 103]
    first, second, third = page.posts

    assert first["date"] == "2026-12-01T10:00:00+00:00"
    assert first["views"] == 1500
    assert "payment agent" in first["text"]
    assert "write now https://t.me/cashagent" in first["text"]
    assert "\nUSDT accepted" in first["text"]

    assert second["text"] == "Neutral own text"
    assert "replyagent" not in second["text"]
    assert "USDT payment agent" not in second["text"]

    assert third["views"] is None
    assert third["text"].count("Grouped caption") == 1
    assert third["text"].count("https://t.me/groupagent") == 1


def test_parse_channel_page_media_only_is_valid_empty_text():
    page = channel.parse_channel_page(fixture_text("channel_media_only.html"))

    assert len(page.posts) == 1
    assert page.posts[0]["post_id"] == 401
    assert page.posts[0]["text"] == ""
    assert page.posts[0]["views"] == 119000
    assert page.skipped_no_id == 0
    assert page.skipped_bad_markup == 0


def test_parse_channel_page_bad_markup_and_missing_ids_are_counted_not_fatal():
    page = channel.parse_channel_page(fixture_text("channel_bad_markup.html"))

    assert [post["post_id"] for post in page.posts] == [302]
    assert page.posts[0]["text"] == "valid survivor"
    assert page.skipped_bad_markup == 1
    assert page.skipped_no_id == 2


def test_parse_channel_page_buttons_preview_and_forwarded_attribution():
    page = channel.parse_channel_page(fixture_text("channel_buttons_forwarded.html"))

    assert page.subscribers == 1500000
    assert len(page.posts) == 3
    first, second, third = page.posts

    first_lines = [line.strip() for line in first["text"].splitlines() if line.strip()]
    assert first_lines[0] == "Кассир работает ежедневно"
    assert any(line.startswith("Написать кассиру https://t.me/buttonagent") for line in first_lines)
    assert "External pay" in first_lines
    assert not any(line.startswith("Callback") for line in first_lines)
    assert "https://t.me/buttonchan/201" not in first["text"]
    assert "tg://resolve?domain=previewagent" in first["text"]

    assert "https://t.me/originchan/77" in second["text"].splitlines()[-1]
    assert "https://t.me/originchan" not in third["text"]


def test_parse_channel_page_not_found_without_channel_info():
    page = channel.parse_channel_page(fixture_text("channel_not_found.html"))

    assert page.not_found is True
    assert page.title is None
    assert page.posts == []


def test_reply_embedded_buttons_previews_and_forwarded_never_enter_text():
    html = """
    <div class="tgme_channel_info"><div class="tgme_channel_info_header"></div></div>
    <div class="tgme_widget_message" data-post="chan/55">
      <div class="tgme_widget_message_bubble">
        <a class="tgme_widget_message_reply" href="https://t.me/chan/44">
          <div class="tgme_widget_message_forwarded_from"><a class="tgme_widget_message_forwarded_from_name" href="https://t.me/replyforward/1"><span>Reply forward</span></a></div>
          <div class="tgme_widget_message_inline_keyboard"><a class="tgme_widget_message_inline_button" href="https://t.me/replybutton">reply button</a></div>
          <a class="tgme_widget_message_link_preview" href="https://t.me/replypreview">preview</a>
          <div class="tgme_widget_message_text js-message_reply_text">quoted cashier</div>
        </a>
        <div class="tgme_widget_message_text js-message_text">own neutral text</div>
      </div>
    </div>
    """

    page = channel.parse_channel_page(html)

    assert len(page.posts) == 1
    assert page.posts[0]["text"] == "own neutral text"


def test_inline_button_class_outside_keyboard_container_is_not_appended():
    html = """
    <div class="tgme_channel_info"><div class="tgme_channel_info_header"></div></div>
    <div class="tgme_widget_message" data-post="chan/56">
      <div class="tgme_widget_message_bubble">
        <div class="tgme_widget_message_text js-message_text">own neutral text</div>
        <a class="tgme_widget_message_inline_button" href="https://t.me/orphanbutton">orphan</a>
      </div>
    </div>
    """

    page = channel.parse_channel_page(html)

    assert page.posts[0]["text"] == "own neutral text"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12.3K", 12300),
        ("1,5M", 1500000),
        ("821", 821),
        ("7k", 7000),
        ("2.9m", 2900000),
        ("1,5", 1),
        ("N/A", None),
        (" 821", None),
        ("12.3.4K", None),
    ],
)
def test_compact_count_conversion_table(raw, expected):
    assert channel._parse_compact_count(raw) == expected


def test_run_parse_success_upserts_source_posts_and_is_idempotent(tmp_path, conn):
    add_source(conn, "testchan")
    body = fixture_text("channel_basic.html")
    transport = MappingTransport({"https://t.me/s/testchan": (200, {}, body)})
    fetcher = make_fetcher(tmp_path / "leads.db", transport)

    try:
        first = channel.run_parse(conn, fetcher)
        assert first == {
            "sources_ok": 1,
            "dead": 0,
            "posts_new": 3,
            "requests": 1,
            "skipped": {
                "redirect": 0,
                "http_error_transient": 0,
                "network_error": 0,
                "captcha": 0,
                "refused_blocked": 0,
                "refused_budget": 0,
                "bad_markup_posts": 0,
                "no_id_posts": 0,
            },
        }

        row = conn.execute(
            "SELECT title, subscribers, description, status FROM sources WHERE username='testchan'"
        ).fetchone()
        assert row[0] == "Cash Source"
        assert row[1] == 12300
        assert "desc contact https://t.me/descagent" in row[2]
        assert row[3] == "candidate"
        assert conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 3

        second = channel.run_parse(conn, fetcher)
        assert second["posts_new"] == 0
        assert second["requests"] == 1
        assert conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 3
    finally:
        fetcher.close()


def test_run_parse_selects_sources_by_score_then_username_and_applies_limit(tmp_path, conn):
    add_source(conn, "gamma", score=1.0)
    add_source(conn, "beta", score=2.0)
    add_source(conn, "alpha", score=1.0)
    body = fixture_text("channel_media_only.html")
    transport = MappingTransport(
        {
            "https://t.me/s/beta": (200, {}, body),
            "https://t.me/s/alpha": (200, {}, body),
        }
    )
    fetcher = make_fetcher(tmp_path / "leads.db", transport)

    try:
        outcome = channel.run_parse(conn, fetcher, source_limit=2)
        assert outcome["sources_ok"] == 2
        assert transport.urls == ["https://t.me/s/beta", "https://t.me/s/alpha"]
    finally:
        fetcher.close()


@pytest.mark.parametrize(
    ("fetch_result", "skipped_key", "expected_dead"),
    [
        (result("redirect", status=302, location="https://t.me/testchan"), "redirect", False),
        (result("http_error", status=404), None, True),
        (result("http_error", status=429), "http_error_transient", False),
        (result("http_error", status=500), "http_error_transient", False),
        (result("network_error"), "network_error", False),
        (result("captcha", status=200, body=b"captcha"), "captcha", False),
        (result("refused_blocked"), "refused_blocked", False),
        (result("refused_budget"), "refused_budget", False),
    ],
)
def test_run_parse_outcome_matrix(conn, fetch_result, skipped_key, expected_dead):
    add_source(conn, "testchan")
    fetcher = StubFetcher(fetch_result)

    outcome = channel.run_parse(conn, fetcher)

    assert outcome["sources_ok"] == 0
    assert outcome["dead"] == (1 if expected_dead else 0)
    for key in outcome["skipped"]:
        expected = 1 if key == skipped_key else 0
        assert outcome["skipped"][key] == expected, key
    status = conn.execute("SELECT status FROM sources WHERE username='testchan'").fetchone()[0]
    assert status == ("dead" if expected_dead else "candidate")


def test_run_parse_ok_not_found_marks_source_dead(conn):
    add_source(conn, "missingchan")
    fetcher = StubFetcher(result("ok", status=200, body=fixture_text("channel_not_found.html").encode("utf-8")))

    outcome = channel.run_parse(conn, fetcher)

    assert outcome["dead"] == 1
    assert outcome["sources_ok"] == 0
    assert conn.execute("SELECT status FROM sources WHERE username='missingchan'").fetchone()[0] == "dead"


def test_run_parse_paginates_before_merges_posts_and_stops_at_max_pages(tmp_path, conn):
    add_source(conn, "pagechan")
    transport = MappingTransport(
        {
            "https://t.me/s/pagechan": (200, {}, fixture_text("channel_page1.html")),
            "https://t.me/s/pagechan?before=109": (200, {}, fixture_text("channel_page2.html")),
        }
    )
    fetcher = make_fetcher(tmp_path / "leads.db", transport)

    try:
        outcome = channel.run_parse(conn, fetcher, max_pages=2)
        assert outcome["sources_ok"] == 1
        assert outcome["posts_new"] == 4
        assert outcome["requests"] == 2
        assert transport.urls == [
            "https://t.me/s/pagechan",
            "https://t.me/s/pagechan?before=109",
        ]
        ids = [row[0] for row in conn.execute("SELECT post_id FROM posts ORDER BY post_id")]
        assert ids == [107, 108, 109, 110]
    finally:
        fetcher.close()


def test_run_parse_max_pages_one_does_not_paginate(tmp_path, conn):
    add_source(conn, "pagechan")
    transport = MappingTransport({"https://t.me/s/pagechan": (200, {}, fixture_text("channel_page1.html"))})
    fetcher = make_fetcher(tmp_path / "leads.db", transport)

    try:
        outcome = channel.run_parse(conn, fetcher, max_pages=1)
        assert outcome["posts_new"] == 2
        assert transport.urls == ["https://t.me/s/pagechan"]
    finally:
        fetcher.close()


def test_run_parse_stops_pagination_when_page_has_no_posts(tmp_path, conn):
    add_source(conn, "pagechan")
    empty_page = fixture_text("channel_media_only.html").replace(
        '<div class="tgme_widget_message js-widget_message" data-post="mediachan/401">',
        '<div class="tgme_widget_message js-widget_message" data-post="mediachan/not-a-number">',
    )
    transport = MappingTransport(
        {
            "https://t.me/s/pagechan": (200, {}, fixture_text("channel_page1.html")),
            "https://t.me/s/pagechan?before=109": (200, {}, empty_page),
        }
    )
    fetcher = make_fetcher(tmp_path / "leads.db", transport)

    try:
        outcome = channel.run_parse(conn, fetcher, max_pages=4)
        assert outcome["requests"] == 2
        assert outcome["posts_new"] == 2
        assert outcome["skipped"]["no_id_posts"] == 1
    finally:
        fetcher.close()


def test_run_parse_stops_pagination_without_progress(tmp_path, conn):
    add_source(conn, "pagechan")
    transport = MappingTransport(
        {
            "https://t.me/s/pagechan": (200, {}, fixture_text("channel_page1.html")),
            "https://t.me/s/pagechan?before=109": (200, {}, fixture_text("channel_page1.html")),
        }
    )
    fetcher = make_fetcher(tmp_path / "leads.db", transport)

    try:
        outcome = channel.run_parse(conn, fetcher, max_pages=4)
        assert outcome["requests"] == 2
        assert outcome["posts_new"] == 2
    finally:
        fetcher.close()


def test_run_parse_bad_markup_counters_are_aggregated(tmp_path, conn):
    add_source(conn, "badchan")
    transport = MappingTransport({"https://t.me/s/badchan": (200, {}, fixture_text("channel_bad_markup.html"))})
    fetcher = make_fetcher(tmp_path / "leads.db", transport)

    try:
        outcome = channel.run_parse(conn, fetcher)
        assert outcome["posts_new"] == 1
        assert outcome["skipped"]["bad_markup_posts"] == 1
        assert outcome["skipped"]["no_id_posts"] == 2
    finally:
        fetcher.close()


def test_register_parse_command_and_handler_use_seams_without_side_effects(tmp_path, monkeypatch, capsys):
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    channel.register(subparsers)

    args = parser.parse_args(["parse", "--limit", "5", "--max-pages", "2", "--db-path", str(tmp_path / "leads.db")])
    assert args.limit == 5
    assert args.max_pages == 2
    assert args.db_path.endswith("leads.db")
    assert callable(args.handler)

    created = {}

    class FakeFetcher:
        def __init__(self, db_path, *, transport=None, sleeper=None):
            created["db_path"] = db_path
            created["transport"] = transport
            created["sleeper"] = sleeper

        def close(self):
            created["closed"] = True

    def fake_transport(url, **kwargs):
        raise AssertionError("transport must not be called")

    def fake_sleeper(seconds):
        raise AssertionError("sleeper must not be called")

    monkeypatch.setattr(channel, "transport_factory", lambda: fake_transport)
    monkeypatch.setattr(channel, "sleeper_factory", lambda: fake_sleeper)
    monkeypatch.setattr(channel, "Fetcher", FakeFetcher)
    monkeypatch.setattr(
        channel,
        "run_parse",
        lambda conn, fetcher, source_limit=None, max_pages=1: {
            "limit": source_limit,
            "pages": max_pages,
        },
    )

    assert args.handler(args) == 0
    assert created["transport"] is fake_transport
    assert created["sleeper"] is fake_sleeper
    assert created["closed"] is True
    assert json.loads(capsys.readouterr().out) == {"limit": 5, "pages": 2}
