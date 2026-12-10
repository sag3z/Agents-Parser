import argparse
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pytest

import agents_parser.collect as collect_module
from agents_parser import db
from agents_parser.collect import register, run
from agents_parser.fetch import Fetcher


FIXTURES = Path(__file__).parent / "fixtures"
TLGRM_URLS = {
    "crypto": "https://tlgrm.ru/channels/crypto",
    "finance": "https://tlgrm.ru/channels/finance",
    "gaming": "https://tlgrm.ru/channels/gaming",
}
EMPTY_SKIPPED = {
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


class FakeClock:
    def __init__(self):
        self.value = datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc).timestamp()

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class FakeSleeper:
    def __init__(self, clock):
        self.clock = clock
        self.calls = []

    def __call__(self, seconds):
        self.calls.append(seconds)
        self.clock.advance(seconds)


class FakeTransport:
    def __init__(self, responses=None, default=(200, {}, b"")):
        self.responses = dict(responses or {})
        self.default = default
        self.calls = []

    def __call__(self, url, *, connect_timeout, read_timeout, max_bytes, user_agent):
        self.calls.append(url)
        response = self.responses.get(url, self.default)
        if isinstance(response, BaseException):
            raise response
        return response


@dataclass
class Harness:
    conn: object
    fetcher: Fetcher
    transport: FakeTransport
    db_path: Path


@pytest.fixture
def make_harness(tmp_path):
    harnesses = []
    counter = 0

    def factory(transport, **fetcher_kwargs):
        nonlocal counter
        counter += 1
        db_path = tmp_path / f"leads-{counter}.db"
        conn = db.connect(db_path)
        db.init_db(conn)
        clock = FakeClock()
        sleeper = FakeSleeper(clock)
        fetcher_kwargs.setdefault("min_interval_sec", 0.0)
        fetcher = Fetcher(
            db_path,
            transport=transport,
            clock=clock,
            sleeper=sleeper,
            **fetcher_kwargs,
        )
        harness = Harness(conn=conn, fetcher=fetcher, transport=transport, db_path=db_path)
        harnesses.append(harness)
        return harness

    yield factory

    for harness in harnesses:
        try:
            harness.fetcher.close()
        except Exception:
            pass
        try:
            harness.conn.close()
        except Exception:
            pass


def load_fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def write_seed(tmp_path, lines, name="seeds.txt") -> Path:
    path = tmp_path / name
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return path


def empty_tlgrm_responses():
    return {url: (200, {}, b"") for url in TLGRM_URLS.values()}


def seed_url(username):
    return f"https://t.me/s/{username}"


def real_fetch_log_count(conn):
    return conn.execute(
        "SELECT COUNT(*) FROM fetch_log WHERE outcome NOT IN ('refused_budget','refused_blocked')"
    ).fetchone()[0]


@pytest.mark.parametrize(
    ("line", "processed", "bad_lines"),
    [
        ("mobcashchannel", 1, 0),
        ("@mobcashchannel", 1, 0),
        ("https://t.me/mobcashchannel", 1, 0),
        ("t.me/mobcashchannel/123", 1, 0),
        ("Hello world", 0, 1),
        ("t.me/joinchat/XXXX", 0, 1),
        ("12345", 0, 1),
        ("share", 0, 1),
    ],
)
def test_seed_line_acceptance_table(make_harness, tmp_path, line, processed, bad_lines):
    transport = FakeTransport(responses=empty_tlgrm_responses())
    harness = make_harness(transport)
    seeds = write_seed(tmp_path, [line])

    result = run(harness.conn, harness.fetcher, seeds)

    assert result["seeds_processed"] == processed
    assert result["skipped"]["seed_bad_lines"] == bad_lines


def test_seed_comments_empty_lines_and_limit_count_only_content_lines(make_harness, tmp_path):
    transport = FakeTransport(responses=empty_tlgrm_responses())
    harness = make_harness(transport)
    seeds = write_seed(
        tmp_path,
        ["# comment", "", "alphaone", "bad line", "bravoone", "charlie"],
    )

    result = run(harness.conn, harness.fetcher, seeds, limit=3)

    assert result["seeds_processed"] == 2
    assert result["skipped"]["seed_bad_lines"] == 1
    assert [url for url in transport.calls if "/s/" in url] == [
        seed_url("alphaone"),
        seed_url("bravoone"),
    ]


def test_limit_two_processes_exactly_two_valid_seed_rows(make_harness, tmp_path):
    transport = FakeTransport(responses=empty_tlgrm_responses())
    harness = make_harness(transport)
    seeds = write_seed(tmp_path, ["alphaone", "bravoone", "charlie"])

    result = run(harness.conn, harness.fetcher, seeds, limit=2)

    assert result["seeds_processed"] == 2
    assert sorted(
        row[0] for row in harness.conn.execute("SELECT username FROM sources WHERE found_via='seed'")
    ) == ["alphaone", "bravoone"]


def test_seed_file_to_candidates_repeat_is_idempotent_and_durable(make_harness, tmp_path):
    responses = empty_tlgrm_responses()
    responses[seed_url("seedchan")] = (200, {}, load_fixture("collect_seed_page.html"))
    transport = FakeTransport(responses=responses)
    harness = make_harness(transport)
    seeds = write_seed(tmp_path, ["seedchan"])

    result = run(harness.conn, harness.fetcher, seeds)

    assert result == {
        "seeds_processed": 1,
        "seed_pages_ok": 1,
        "candidates_new": 7,
        "candidates_total": 7,
        "skipped": dict(EMPTY_SKIPPED),
        "requests": 4,
    }
    assert len(transport.calls) == 4
    assert real_fetch_log_count(harness.conn) == len(transport.calls)

    rows = harness.conn.execute(
        "SELECT username, url, title, subscribers, description, found_via, status FROM sources"
    ).fetchall()
    by_username = {row[0]: row for row in rows}
    assert by_username["seedchan"][1:] == (
        "https://t.me/seedchan",
        "Seed Channel",
        12300,
        "Description mentions @desccandidate and reference.",
        "seed",
        "candidate",
    )
    expected_outbound = {
        "desccandidate",
        "descrefcandidate",
        "textcandidate",
        "anchorcandidate",
        "previewcandidate",
        "buttoncandidate",
    }
    assert expected_outbound.issubset(set(by_username))
    for username in expected_outbound:
        row = by_username[username]
        assert row[1] == f"https://t.me/{username}"
        assert row[2:5] == (None, None, None)
        assert row[5] == "outbound:seedchan"
        assert row[6] == "candidate"

    count_before = harness.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    found_before = dict(harness.conn.execute("SELECT username, found_via FROM sources"))
    second = run(harness.conn, harness.fetcher, seeds)

    assert second["candidates_new"] == 0
    assert second["candidates_total"] == 7
    assert second["requests"] == 4
    assert harness.conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == count_before
    assert dict(harness.conn.execute("SELECT username, found_via FROM sources")) == found_before
    assert real_fetch_log_count(harness.conn) == len(transport.calls)

    harness.conn.close()
    reopened = db.connect(harness.db_path)
    assert reopened.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == count_before
    reopened.close()


def test_verified_candidate_status_and_first_seen_are_not_touched(make_harness, tmp_path):
    responses = empty_tlgrm_responses()
    responses[seed_url("seedchan")] = (200, {}, load_fixture("collect_seed_page.html"))
    transport = FakeTransport(responses=responses)
    harness = make_harness(transport)
    first_seen = datetime(2026, 1, 1, 1, 2, 3, tzinfo=timezone.utc)
    db.upsert_source(
        harness.conn,
        username="anchorcandidate",
        url="https://t.me/anchorcandidate",
        found_via="seed",
        now=first_seen,
    )
    db.set_source_status(harness.conn, "anchorcandidate", "verified")
    before = harness.conn.execute(
        "SELECT first_seen, status, found_via FROM sources WHERE username='anchorcandidate'"
    ).fetchone()
    seeds = write_seed(tmp_path, ["seedchan"])

    run(harness.conn, harness.fetcher, seeds)

    after = harness.conn.execute(
        "SELECT first_seen, status, found_via FROM sources WHERE username='anchorcandidate'"
    ).fetchone()
    assert after == before


def test_tlgrm_pass_records_card_candidates_metrics_and_skip_counters(make_harness, tmp_path):
    responses = empty_tlgrm_responses()
    responses[TLGRM_URLS["crypto"]] = (200, {}, load_fixture("tlgrm_crypto_mixed.html"))
    transport = FakeTransport(responses=responses)
    harness = make_harness(transport)
    seeds = write_seed(tmp_path, [])

    result = run(harness.conn, harness.fetcher, seeds)

    assert result["seeds_processed"] == 0
    assert result["candidates_new"] == 4
    assert result["candidates_total"] == 4
    assert result["requests"] == 3
    assert result["skipped"]["invite"] == 1
    assert result["skipped"]["tlgrm_bad_cards"] == 1
    assert result["skipped"]["seed_bad_lines"] == 0

    rows = harness.conn.execute(
        "SELECT username, title, subscribers, description, found_via FROM sources"
    ).fetchall()
    by_username = {row[0]: row for row in rows}
    assert set(by_username) == {"cryptoone", "promochan", "resolvechan", "emptyfields"}
    assert by_username["cryptoone"][1:] == (
        "Crypto One",
        2067899,
        "Crypto news and trading",
        "tlgrm:crypto",
    )
    assert by_username["emptyfields"][1:] == (None, None, None, "tlgrm:crypto")


def test_rich_tlgrm_metrics_survive_later_poor_outbound_duplicate(make_harness, tmp_path):
    responses = empty_tlgrm_responses()
    responses[TLGRM_URLS["crypto"]] = (200, {}, load_fixture("tlgrm_crypto_rich.html"))
    transport = FakeTransport(responses=responses)
    harness = make_harness(transport)
    empty_seeds = write_seed(tmp_path, [], name="empty-seeds.txt")

    first = run(harness.conn, harness.fetcher, empty_seeds)
    assert first["candidates_new"] == 1

    responses[TLGRM_URLS["crypto"]] = (200, {}, b"")
    poor_page = load_fixture("collect_seed_page.html").replace(
        b"anchorcandidate", b"richcandidate"
    )
    responses[seed_url("seedchan")] = (200, {}, poor_page)
    seeds = write_seed(tmp_path, ["seedchan"], name="second-seeds.txt")
    run(harness.conn, harness.fetcher, seeds)

    row = harness.conn.execute(
        "SELECT title, subscribers, description, found_via FROM sources WHERE username='richcandidate'"
    ).fetchone()
    assert row == (
        "Rich Candidate",
        45678,
        "Rich catalog description",
        "tlgrm:crypto",
    )


def test_fetch_outcome_matrix_is_counted_and_does_not_drop_run(make_harness, tmp_path):
    responses = empty_tlgrm_responses()
    responses[seed_url("redirectseed")] = (302, {"location": "https://t.me/login"}, b"")
    responses[seed_url("networkseed")] = OSError("simulated network failure")
    responses[seed_url("httperrorseed")] = (503, {}, b"server error")
    responses[seed_url("okemptyseed")] = (200, {}, load_fixture("collect_empty_page.html"))
    transport = FakeTransport(responses=responses)
    harness = make_harness(transport)
    seeds = write_seed(tmp_path, ["redirectseed", "networkseed", "httperrorseed", "okemptyseed"])

    result = run(harness.conn, harness.fetcher, seeds)

    assert result["seeds_processed"] == 4
    assert result["seed_pages_ok"] == 0
    assert result["skipped"]["redirect"] == 1
    assert result["skipped"]["network_error"] == 1
    assert result["skipped"]["http_error"] == 1
    assert result["skipped"]["captcha"] == 0
    assert result["requests"] == 7
    statuses = harness.conn.execute("SELECT username, status FROM sources").fetchall()
    assert statuses and all(status == "candidate" for _, status in statuses)


def test_stray_bubble_without_post_structure_is_not_channel_page(make_harness, tmp_path):
    responses = empty_tlgrm_responses()
    responses[seed_url("straybubble")] = (
        200,
        {},
        b"""
        <div class="tgme_widget_message_bubble">
          <a href="https://t.me/notacandidate">not a post link</a>
        </div>
        """,
    )
    transport = FakeTransport(responses=responses)
    harness = make_harness(transport)
    seeds = write_seed(tmp_path, ["straybubble"])

    result = run(harness.conn, harness.fetcher, seeds)

    assert result["seed_pages_ok"] == 0
    usernames = {row[0] for row in harness.conn.execute("SELECT username FROM sources")}
    assert usernames == {"straybubble"}


def test_captcha_blocks_following_tme_requests_but_not_tlgrm_pass(make_harness, tmp_path):
    responses = empty_tlgrm_responses()
    responses[seed_url("captchaseed")] = (200, {}, b"please solve this captcha")
    transport = FakeTransport(responses=responses)
    harness = make_harness(transport)
    seeds = write_seed(tmp_path, ["captchaseed", "nextseed"])

    result = run(harness.conn, harness.fetcher, seeds)

    assert result["seeds_processed"] == 2
    assert result["skipped"]["captcha"] == 1
    assert result["skipped"]["refused_blocked"] == 1
    assert result["requests"] == 4
    assert len(transport.calls) == 4
    assert real_fetch_log_count(harness.conn) == len(transport.calls)
    assert harness.conn.execute("SELECT COUNT(*) FROM fetch_log").fetchone()[0] == 5


def test_budget_refusal_stops_loops_and_requests_count_excludes_synthetic_rows(make_harness, tmp_path):
    transport = FakeTransport(responses=empty_tlgrm_responses())
    harness = make_harness(transport, max_requests_per_run=1)
    seeds = write_seed(tmp_path, ["alphaone", "bravoone"])

    result = run(harness.conn, harness.fetcher, seeds)

    assert result["seeds_processed"] == 2
    assert result["skipped"]["refused_budget"] == 1
    assert result["requests"] == 1
    assert len(transport.calls) == 1
    outcomes = [row[0] for row in harness.conn.execute("SELECT outcome FROM fetch_log ORDER BY id")]
    assert outcomes == ["ok", "refused_budget"]


def test_invite_service_private_and_none_candidates_are_counted_not_inserted(make_harness, tmp_path):
    responses = empty_tlgrm_responses()
    responses[seed_url("inviteseed")] = (200, {}, load_fixture("collect_invites_page.html"))
    transport = FakeTransport(responses=responses)
    harness = make_harness(transport)
    seeds = write_seed(tmp_path, ["inviteseed"])

    result = run(harness.conn, harness.fetcher, seeds)

    assert result["candidates_new"] == 2
    assert result["skipped"]["invite"] == 3
    assert result["skipped"]["service_or_private"] == 3
    usernames = {row[0] for row in harness.conn.execute("SELECT username FROM sources")}
    assert usernames == {"inviteseed", "validtarget"}


def test_register_is_side_effect_free_and_idempotent_on_empty_subparsers():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()

    register(subparsers)
    register(subparsers)

    assert list(subparsers.choices).count("collect") == 1
    args = parser.parse_args(["collect"])
    assert args.seed_file is None
    assert args.limit is None
    assert args.db_path == "data/leads.db"
    assert callable(args.handler)
    assert collect_module.transport_factory is None
    assert collect_module.sleeper_factory is None


def test_registered_handler_builds_fetcher_through_seams_and_prints_json(
    tmp_path, monkeypatch, capsys
):
    transport = FakeTransport()
    monkeypatch.setattr(collect_module, "transport_factory", lambda: transport)
    monkeypatch.setattr(collect_module, "sleeper_factory", lambda: lambda seconds: None)
    seeds = write_seed(tmp_path, ["alphaone"])
    db_path = tmp_path / "cli.db"
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    register(subparsers)
    args = parser.parse_args(
        ["collect", "--seed-file", str(seeds), "--limit", "1", "--db-path", str(db_path)]
    )

    assert args.handler(args) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["seeds_processed"] == 1
    assert payload["requests"] == len(transport.calls) == 4
