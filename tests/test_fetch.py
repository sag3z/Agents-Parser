import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agents_parser import db
from agents_parser.fetch import Fetcher


FIXED_EPOCH = datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc).timestamp()
FIXED_DAY_TS = "2026-01-02T01:02:03Z"


class FakeClock:
    def __init__(self, start=FIXED_EPOCH):
        self.value = float(start)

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


def prepare_db(path):
    conn = db.connect(path)
    db.init_db(conn)
    return conn


def make_fetcher(tmp_path, transport, **kwargs):
    path = tmp_path / "leads.db"
    conn = prepare_db(path)
    conn.close()
    clock = kwargs.pop("clock", FakeClock())
    sleeper = kwargs.pop("sleeper", FakeSleeper(clock))
    fetcher = Fetcher(
        path,
        transport=transport,
        clock=clock,
        sleeper=sleeper,
        min_interval_sec=kwargs.pop("min_interval_sec", 0.0),
        **kwargs,
    )
    return fetcher, clock, sleeper, path


def log_rows(path):
    conn = db.connect(path)
    rows = conn.execute(
        "SELECT url, status, bytes, outcome FROM fetch_log ORDER BY id"
    ).fetchall()
    conn.close()
    return rows


def test_successful_request_logs_exactly_one_row_and_passes_transport_contract(tmp_path):
    calls = []

    def transport(url, *, connect_timeout, read_timeout, max_bytes, user_agent):
        calls.append(
            (
                url,
                {
                    "connect_timeout": connect_timeout,
                    "read_timeout": read_timeout,
                    "max_bytes": max_bytes,
                    "user_agent": user_agent,
                },
            )
        )
        return 200, {}, b"hello"

    fetcher, clock, sleeper, path = make_fetcher(
        tmp_path,
        transport,
        connect_timeout=4.0,
        read_timeout=6.0,
        max_bytes=123,
        user_agent="TestAgent/1",
    )
    result = fetcher.get("https://t.me/example")

    assert result.status == 200
    assert result.body == b"hello"
    assert result.outcome == "ok"
    assert result.error is None
    assert result.location is None
    assert calls == [
        (
            "https://t.me/example",
            {
                "connect_timeout": 4.0,
                "read_timeout": 6.0,
                "max_bytes": 123,
                "user_agent": "TestAgent/1",
            },
        )
    ]
    assert fetcher.request_count == 1
    assert sleeper.calls == []
    assert log_rows(path) == [("https://t.me/example", 200, 5, "ok")]
    fetcher.close()


def test_rate_limit_same_host_and_independence_of_different_hosts(tmp_path):
    def transport(url, **kwargs):
        return 200, {}, b"ok"

    fetcher, clock, sleeper, path = make_fetcher(
        tmp_path, transport, min_interval_sec=3.0
    )

    fetcher.get("https://t.me/one")
    clock.advance(1.0)
    fetcher.get("https://t.me/two")
    clock.advance(0.5)
    fetcher.get("https://t.me/three")

    assert sleeper.calls == [2.0, 2.5]
    assert fetcher.request_count == 3

    sleeper.calls.clear()
    fetcher.get("https://other.example/one")
    fetcher.get("https://another.example/two")
    assert sleeper.calls == []
    fetcher.close()


def test_host_normalization_case_www_and_default_port_share_rate_key(tmp_path):
    def transport(url, **kwargs):
        return 200, {}, b"ok"

    fetcher, clock, sleeper, path = make_fetcher(
        tmp_path, transport, min_interval_sec=3.0
    )
    fetcher.get("https://www.T.ME/first")
    clock.advance(1.0)
    fetcher.get("https://t.me:443/second")

    assert sleeper.calls == [2.0]
    fetcher.close()


def test_block_persists_after_restart_and_parent_block_covers_subdomain(tmp_path):
    calls = []

    def transport(url, **kwargs):
        calls.append(url)
        if url.startswith("https://t.me/"):
            return 403, {}, b"forbidden"
        return 200, {}, b"ok"

    fetcher, clock, sleeper, path = make_fetcher(tmp_path, transport)
    first = fetcher.get("https://t.me/forbidden")
    assert first.outcome == "http_error"
    assert first.status == 403
    fetcher.close()

    before = list(calls)
    restarted = Fetcher(
        path,
        transport=transport,
        clock=FakeClock(),
        sleeper=lambda seconds: None,
        min_interval_sec=0.0,
    )
    refused_parent = restarted.get("https://www.t.me/anything")
    refused_subdomain = restarted.get("https://sub.t.me/anything")

    assert refused_parent.status == 0
    assert refused_parent.body == b""
    assert refused_parent.outcome == "refused_blocked"
    assert refused_subdomain.outcome == "refused_blocked"
    assert calls == before  # no transport call happened after the persisted block
    assert restarted.request_count == 0

    rows = log_rows(path)
    assert [row[3] for row in rows] == ["http_error", "refused_blocked", "refused_blocked"]

    conn = db.connect(path)
    blocked = conn.execute("SELECT host, reason FROM blocked_hosts").fetchall()
    conn.close()
    assert blocked == [("t.me", "http_403")]
    restarted.close()


def test_http_429_also_blocks_host(tmp_path):
    def transport(url, **kwargs):
        return 429, {}, b"too many requests"

    fetcher, clock, sleeper, path = make_fetcher(tmp_path, transport)
    assert fetcher.get("https://limited.test/").outcome == "http_error"
    assert fetcher.get("https://limited.test/").outcome == "refused_blocked"

    conn = db.connect(path)
    assert conn.execute("SELECT reason FROM blocked_hosts WHERE host='limited.test'").fetchone() == (
        "http_429",
    )
    conn.close()
    fetcher.close()


def test_subdomain_block_does_not_block_parent(tmp_path):
    def transport(url, **kwargs):
        if url.startswith("https://sub.t.me/"):
            return 403, {}, b"forbidden"
        return 200, {}, b"ok"

    fetcher, clock, sleeper, path = make_fetcher(tmp_path, transport)
    assert fetcher.get("https://sub.t.me/x").outcome == "http_error"
    parent = fetcher.get("https://t.me/x")
    assert parent.outcome == "ok"
    assert parent.status == 200
    fetcher.close()


def test_redirect_is_not_followed_and_is_logged_with_location(tmp_path):
    calls = []

    def transport(url, **kwargs):
        calls.append(url)
        return 301, {"Location": "https://t.me/target"}, b"redirect body"

    fetcher, clock, sleeper, path = make_fetcher(tmp_path, transport)
    result = fetcher.get("https://t.me/source")

    assert result.status == 301
    assert result.outcome == "redirect"
    assert result.body == b""
    assert result.location == "https://t.me/target"
    assert calls == ["https://t.me/source"]
    assert log_rows(path) == [("https://t.me/source", 301, len(b"redirect body"), "redirect")]
    fetcher.close()


def test_network_error_from_never_answering_transport_does_not_crash(tmp_path):
    def transport(url, **kwargs):
        raise TimeoutError("simulated read timeout")

    fetcher, clock, sleeper, path = make_fetcher(tmp_path, transport)
    result = fetcher.get("https://t.me/slow")

    assert result.status == 0
    assert result.body == b""
    assert result.outcome == "network_error"
    assert result.location is None
    assert "timeout" in result.error.lower()
    assert fetcher.request_count == 1
    assert log_rows(path) == [("https://t.me/slow", 0, 0, "network_error")]
    fetcher.close()


def test_captcha_marker_at_status_200_blocks_host(tmp_path):
    def transport(url, **kwargs):
        return 200, {}, b"please solve this CAPTCHA to continue"

    fetcher, clock, sleeper, path = make_fetcher(tmp_path, transport)
    result = fetcher.get("https://t.me/captcha")

    assert result.status == 200
    assert result.outcome == "captcha"
    assert result.body == b"please solve this CAPTCHA to continue"

    refused = fetcher.get("https://t.me/captcha")
    assert refused.outcome == "refused_blocked"
    assert fetcher.request_count == 1
    assert [row[3] for row in log_rows(path)] == ["captcha", "refused_blocked"]
    fetcher.close()


def test_captcha_scan_is_limited_to_first_64_kib(tmp_path):
    bodies = iter(
        [
            b"x" * (64 * 1024) + b"captcha",
            b"x" * 100 + b"captcha" + b"x" * (70 * 1024),
        ]
    )

    def transport(url, **kwargs):
        return 200, {}, next(bodies)

    fetcher, clock, sleeper, path = make_fetcher(tmp_path, transport)
    assert fetcher.get("https://one.test/").outcome == "ok"
    assert fetcher.get("https://two.test/").outcome == "captcha"
    fetcher.close()


def test_per_run_budget_numeric_example_limit_three(tmp_path):
    calls = []

    def transport(url, **kwargs):
        calls.append(url)
        return 200, {}, b"ok"

    fetcher, clock, sleeper, path = make_fetcher(
        tmp_path, transport, max_requests_per_run=3, max_requests_per_day=100
    )
    assert fetcher.get("https://a.test/1").outcome == "ok"
    assert fetcher.get("https://a.test/2").outcome == "ok"
    # Limit 3, executed 2: exactly one more real request is available.
    assert fetcher.get("https://a.test/3").outcome == "ok"
    refused = fetcher.get("https://a.test/4")

    assert refused.status == 0
    assert refused.body == b""
    assert refused.outcome == "refused_budget"
    assert refused.location is None
    assert len(calls) == 3
    assert fetcher.request_count == 3
    assert [row[3] for row in log_rows(path)] == ["ok", "ok", "ok", "refused_budget"]
    fetcher.close()


def test_daily_budget_survives_restart_and_refusals_do_not_consume_it(tmp_path):
    path = tmp_path / "leads.db"
    conn = prepare_db(path)
    conn.execute(
        "INSERT INTO fetch_log(ts, url, status, bytes, outcome) VALUES (?, ?, ?, ?, ?)",
        (FIXED_DAY_TS, "https://seeded.test/ok", 200, 10, "ok"),
    )
    conn.execute(
        "INSERT INTO fetch_log(ts, url, status, bytes, outcome) VALUES (?, ?, ?, ?, ?)",
        (FIXED_DAY_TS, "https://seeded.test/refusal", 0, 0, "refused_budget"),
    )
    conn.commit()
    conn.close()

    def transport(url, **kwargs):
        return 200, {}, b"ok"

    fetcher = Fetcher(
        path,
        transport=transport,
        clock=FakeClock(),
        sleeper=lambda seconds: None,
        min_interval_sec=0.0,
        max_requests_per_run=100,
        max_requests_per_day=2,
    )
    assert fetcher.get("https://a.test/1").outcome == "ok"  # seeded ok + this row = 2
    refused = fetcher.get("https://a.test/2")
    assert refused.outcome == "refused_budget"
    fetcher.close()

    restarted = Fetcher(
        path,
        transport=transport,
        clock=FakeClock(),
        sleeper=lambda seconds: None,
        min_interval_sec=0.0,
        max_requests_per_run=100,
        max_requests_per_day=2,
    )
    assert restarted.get("https://a.test/3").outcome == "refused_budget"
    restarted.close()


def test_non_http_schemes_raise_valueerror_before_logging_or_transport(tmp_path):
    calls = []

    def transport(url, **kwargs):
        calls.append(url)
        return 200, {}, b"ok"

    fetcher, clock, sleeper, path = make_fetcher(tmp_path, transport)
    for url in ["ftp://t.me/file", "file:///tmp/x"]:
        with pytest.raises(ValueError):
            fetcher.get(url)

    assert calls == []
    assert log_rows(path) == []
    assert fetcher.request_count == 0
    fetcher.close()


def test_fetcher_journal_and_runner_rows_are_durable_without_caller_commit(tmp_path):
    path = tmp_path / "leads.db"
    runner_conn = prepare_db(path)
    source_id = db.upsert_source(
        runner_conn,
        username="durablesource",
        url="https://t.me/durablesource",
        now=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )

    def transport(url, **kwargs):
        return 200, {}, b"ok"

    fetcher = Fetcher(
        path,
        transport=transport,
        clock=FakeClock(),
        sleeper=lambda seconds: None,
        min_interval_sec=0.0,
    )
    assert fetcher.get("https://t.me/durablesource").outcome == "ok"

    # Neither caller commits or closes cleanly before this check in the same process.
    verify = db.connect(path)
    assert verify.execute("SELECT id FROM sources WHERE username='durablesource'").fetchone() == (
        source_id,
    )
    assert verify.execute("SELECT COUNT(*) FROM fetch_log").fetchone()[0] == 1
    verify.close()
    fetcher.close()
    runner_conn.close()


class _ThreadingServer(ThreadingHTTPServer):
    daemon_threads = True


@contextmanager
def loopback_server(handler_cls):
    server = _ThreadingServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def quiet_handler(cls):
    cls.log_message = lambda self, format, *args: None
    return cls


def test_urllib_transport_truncates_large_loopback_body_at_max_bytes(tmp_path):
    body = b"x" * 1000

    @quiet_handler
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with loopback_server(Handler) as base_url:
        path = tmp_path / "leads.db"
        conn = prepare_db(path)
        conn.close()
        fetcher = Fetcher(path, max_bytes=100, min_interval_sec=0.0)
        result = fetcher.get(base_url + "/large")

    assert result.outcome == "ok"
    assert len(result.body) <= 100
    assert log_rows(path)[0][2] <= 100
    fetcher.close()


def test_urllib_transport_read_timeout_is_enforced_on_slow_loopback_body(tmp_path):
    @quiet_handler
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            time.sleep(0.8)
            try:
                self.wfile.write(b"too-late")
            except (BrokenPipeError, ConnectionResetError):
                pass

    with loopback_server(Handler) as base_url:
        path = tmp_path / "leads.db"
        conn = prepare_db(path)
        conn.close()
        fetcher = Fetcher(
            path,
            connect_timeout=1.0,
            read_timeout=0.2,
            min_interval_sec=0.0,
        )
        started = time.monotonic()
        result = fetcher.get(base_url + "/slow")
        elapsed = time.monotonic() - started

    assert result.outcome == "network_error"
    assert result.status == 0
    assert elapsed < 2.0
    assert log_rows(path) == [(base_url + "/slow", 0, 0, "network_error")]
    fetcher.close()


def test_urllib_transport_does_not_auto_follow_loopback_redirect(tmp_path):
    hits = []

    @quiet_handler
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            if self.path == "/start":
                self.send_response(301)
                self.send_header("Location", "/target")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

    with loopback_server(Handler) as base_url:
        path = tmp_path / "leads.db"
        conn = prepare_db(path)
        conn.close()
        fetcher = Fetcher(path, min_interval_sec=0.0)
        result = fetcher.get(base_url + "/start")

    assert hits == ["/start"]
    assert result.status == 301
    assert result.outcome == "redirect"
    assert result.location == "/target"
    assert result.body == b""
    fetcher.close()
