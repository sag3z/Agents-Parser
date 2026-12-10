"""Polite, persistent fetcher for public HTTP(S) pages.

Fetcher instances are deliberately not thread-safe. Project v1 is single-process
and single-threaded; create one Fetcher per process/run, do not share it across
threads, and do not model concurrent writers to the same database in v1.
"""

from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from os import PathLike
from urllib.parse import urlsplit

from .db import connect, init_db


@dataclass
class FetchResult:
    status: int
    body: bytes
    outcome: str
    error: str | None
    location: str | None


class _ReadTimeoutHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, read_timeout=None, **kwargs):
        self._read_timeout = read_timeout
        super().__init__(*args, **kwargs)

    def connect(self):
        super().connect()
        if self.sock is not None and self._read_timeout is not None:
            self.sock.settimeout(self._read_timeout)


class _ReadTimeoutHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, read_timeout=None, **kwargs):
        self._read_timeout = read_timeout
        super().__init__(*args, **kwargs)

    def connect(self):
        # TCP connection, proxy tunnel setup and TLS handshake all run under the
        # connect timeout supplied to the constructor. Only after connect() has
        # completed does the socket switch to the separate read timeout.
        super().connect()
        if self.sock is not None and self._read_timeout is not None:
            self.sock.settimeout(self._read_timeout)


class _HTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, read_timeout):
        super().__init__()
        self._read_timeout = read_timeout

    def http_open(self, req):
        return self.do_open(
            _ReadTimeoutHTTPConnection,
            req,
            read_timeout=self._read_timeout,
        )


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, read_timeout):
        super().__init__()
        self._read_timeout = read_timeout

    def https_open(self, req):
        return self.do_open(
            _ReadTimeoutHTTPSConnection,
            req,
            context=self._context,
            read_timeout=self._read_timeout,
        )


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _urllib_transport(
    url: str,
    *,
    connect_timeout: float,
    read_timeout: float,
    max_bytes: int,
    user_agent: str,
) -> tuple[int, dict[str, str], bytes]:
    """Stdlib transport.

    Enforcement points: urllib passes ``connect_timeout`` into the connection
    constructor, where it governs TCP connect/tunnel/TLS handshake; the custom
    connection classes then call ``socket.settimeout(read_timeout)`` immediately
    after connect, so response-header and body reads are bounded by the separate
    read timeout. The body is read with the documented ``read(max_bytes + 1)``
    pattern and truncated to ``max_bytes`` before returning. The opener contains
    no following redirect handler, so 3xx responses come back as responses
    (surfaced through urllib's HTTPError path) instead of being followed.
    """
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
        _HTTPHandler(read_timeout),
        _HTTPSHandler(read_timeout),
    )
    request = urllib.request.Request(
        url,
        headers={"User-Agent": user_agent},
        method="GET",
    )
    try:
        response = opener.open(request, timeout=connect_timeout)
    except urllib.error.HTTPError as exc:
        # urllib represents non-2xx responses, including redirects that were not
        # followed, as HTTPError. The object still carries status/headers/body.
        response = exc

    try:
        body = response.read(max_bytes + 1)[:max_bytes]
        headers = {str(name).lower(): str(value) for name, value in response.headers.items()}
        status = int(response.getcode())
    finally:
        response.close()
    return status, headers, body


class Fetcher:
    """Single-threaded polite fetcher; instances are not thread-safe."""

    def __init__(
        self,
        db_path: str | PathLike[str],
        *,
        min_interval_sec: float = 3.0,
        max_requests_per_run: int = 150,
        max_requests_per_day: int = 250,
        connect_timeout: float = 10.0,
        read_timeout: float = 20.0,
        max_bytes: int = 5_000_000,
        user_agent: str = "AgentsParser/0.1 (research; contact: owner)",
        transport=None,
        clock=None,
        sleeper=None,
        captcha_markers=None,
    ):
        self._db_path = db_path
        self._conn = connect(db_path)
        init_db(self._conn)
        self._min_interval_sec = float(min_interval_sec)
        self._max_requests_per_run = int(max_requests_per_run)
        self._max_requests_per_day = int(max_requests_per_day)
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._max_bytes = int(max_bytes)
        self._user_agent = user_agent
        self._transport = transport if transport is not None else _urllib_transport
        self._clock = clock if clock is not None else time.time
        self._sleeper = sleeper if sleeper is not None else time.sleep
        self._captcha_markers = list(
            captcha_markers
            if captcha_markers is not None
            else ["captcha", "cloudflare", "ddos-guard", "are you a robot"]
        )
        self._last_request_at: dict[str, float] = {}
        self._request_count = 0

    @property
    def request_count(self) -> int:
        """Number of real transport invocations performed by this process instance."""
        return self._request_count

    def close(self) -> None:
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    def _now_iso_and_day(self) -> tuple[str, str]:
        moment = datetime.fromtimestamp(float(self._clock()), tz=timezone.utc)
        iso = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
        return iso, iso[:10]

    def _log_row(self, *, ts: str, url: str, status: int, byte_count: int, outcome: str) -> None:
        self._conn.execute(
            "INSERT INTO fetch_log(ts, url, status, bytes, outcome) VALUES (?, ?, ?, ?, ?)",
            (ts, url, int(status), int(byte_count), outcome),
        )
        self._conn.commit()

    def _block_host(self, *, host: str, ts: str, reason: str) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO blocked_hosts(host, ts, reason) VALUES (?, ?, ?)",
            (host, ts, reason),
        )
        self._conn.commit()

    def _split_and_validate_url(self, url: str):
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            raise ValueError(f"only http/https URLs are allowed: {url!r}")
        host = parts.hostname
        if not host:
            raise ValueError(f"URL has no host: {url!r}")
        try:
            port = parts.port
        except ValueError as exc:
            raise ValueError(f"URL has an invalid port: {url!r}") from exc
        host_only = host.lower()
        if host_only.startswith("www."):
            host_only = host_only[4:]
        default_port = 443 if scheme == "https" else 80
        key = host_only
        if port is not None and port != default_port:
            key = f"{host_only}:{port}"
        return key, host_only

    def _blocked_reason(self, host_key: str, host_only: str) -> str | None:
        candidates: list[str] = []

        def add(candidate: str) -> None:
            if candidate and candidate not in candidates:
                candidates.append(candidate)

        add(host_key)
        labels = host_only.split(".")
        for index in range(len(labels)):
            add(".".join(labels[index:]))
        if not candidates:
            return None
        placeholders = ",".join("?" for _ in candidates)
        rows = self._conn.execute(
            f"SELECT host, reason FROM blocked_hosts WHERE host IN ({placeholders})",
            candidates,
        ).fetchall()
        reasons = {host: reason for host, reason in rows}
        for candidate in candidates:
            if candidate in reasons:
                return str(reasons[candidate])
        return None

    def _daily_real_request_count(self, day: str) -> int:
        row = self._conn.execute(
            """
            SELECT COUNT(*) FROM fetch_log
            WHERE substr(ts, 1, 10)=?
              AND outcome NOT IN ('refused_blocked', 'refused_budget')
            """,
            (day,),
        ).fetchone()
        return int(row[0])

    def _synthetic_refusal(self, url: str, outcome: str, ts: str) -> FetchResult:
        self._log_row(ts=ts, url=url, status=0, byte_count=0, outcome=outcome)
        return FetchResult(status=0, body=b"", outcome=outcome, error=None, location=None)

    def _captcha_found(self, body: bytes) -> bool:
        sample = body[: 64 * 1024].decode("utf-8", errors="replace").lower()
        return any(marker.lower() in sample for marker in self._captcha_markers)

    def get(self, url: str) -> FetchResult:
        host_key, host_only = self._split_and_validate_url(url)
        ts, day = self._now_iso_and_day()

        if self._blocked_reason(host_key, host_only) is not None:
            return self._synthetic_refusal(url, "refused_blocked", ts)

        if (
            self._daily_real_request_count(day) >= self._max_requests_per_day
            or self._request_count >= self._max_requests_per_run
        ):
            return self._synthetic_refusal(url, "refused_budget", ts)

        now = float(self._clock())
        last = self._last_request_at.get(host_key)
        if last is not None:
            delay = self._min_interval_sec - (now - last)
            if delay > 0:
                self._sleeper(delay)
                now = float(self._clock())
        self._last_request_at[host_key] = now
        self._request_count += 1

        try:
            status, headers, body = self._transport(
                url,
                connect_timeout=self._connect_timeout,
                read_timeout=self._read_timeout,
                max_bytes=self._max_bytes,
                user_agent=self._user_agent,
            )
        except Exception as exc:
            error = str(exc) or exc.__class__.__name__
            ts, _ = self._now_iso_and_day()
            self._log_row(ts=ts, url=url, status=0, byte_count=0, outcome="network_error")
            return FetchResult(
                status=0,
                body=b"",
                outcome="network_error",
                error=error,
                location=None,
            )

        status = int(status)
        headers = {str(name).lower(): str(value) for name, value in dict(headers).items()}
        body = bytes(body)
        byte_count = len(body)
        captcha = self._captcha_found(body)

        if captcha:
            outcome = "captcha"
        elif 200 <= status < 300:
            outcome = "ok"
        elif 300 <= status < 400:
            outcome = "redirect"
        else:
            outcome = "http_error"

        ts, _ = self._now_iso_and_day()
        self._log_row(ts=ts, url=url, status=status, byte_count=byte_count, outcome=outcome)

        if captcha or status in (403, 429):
            reason = "captcha" if captcha else f"http_{status}"
            self._block_host(host=host_key, ts=ts, reason=reason)

        if outcome == "redirect":
            return FetchResult(
                status=status,
                body=b"",
                outcome=outcome,
                error=None,
                location=headers.get("location"),
            )
        return FetchResult(
            status=status,
            body=body,
            outcome=outcome,
            error=None,
            location=None,
        )
