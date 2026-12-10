import codecs
import csv
import json
import sqlite3
from pathlib import Path

import pytest

from agents_parser import channel, cli, collect
from agents_parser.db import connect, set_source_status, upsert_source


FIXTURES = Path(__file__).parent / "fixtures"
AUXILIARY_CHANNELS = {
    "agentone",
    "leaduser",
    "outboundchan",
    "tlgrmalpha",
    "tlgrmbeta",
}
EXPECTED_SOURCES = {"intseedchan", *AUXILIARY_CHANNELS}


class FixtureTransport:
    def __init__(self):
        self.calls: list[str] = []

    def __call__(self, url, *, connect_timeout, read_timeout, max_bytes, user_agent):
        self.calls.append(url)
        fixture = None
        if url == "https://t.me/s/intseedchan":
            fixture = FIXTURES / "int_seed_channel.html"
        elif url == "https://t.me/s/intseedchan?before=101":
            fixture = FIXTURES / "int_seed_channel_page2.html"
        elif url == "https://tlgrm.ru/channels/crypto":
            fixture = FIXTURES / "int_tlgrm_crypto.html"
        elif url in {
            "https://tlgrm.ru/channels/finance",
            "https://tlgrm.ru/channels/gaming",
        }:
            fixture = FIXTURES / "int_tlgrm_empty.html"
        elif url.startswith("https://t.me/s/"):
            username = url.removeprefix("https://t.me/s/")
            if username in AUXILIARY_CHANNELS:
                fixture = FIXTURES / "int_empty_channel.html"

        if fixture is None:
            raise RuntimeError(f"unknown fixture URL: {url}")
        return 200, {"content-type": "text/html; charset=utf-8"}, fixture.read_bytes()


@pytest.fixture
def fixture_transport(monkeypatch):
    transport = FixtureTransport()
    sleeper = lambda seconds: None
    monkeypatch.setattr(collect, "transport_factory", lambda: transport)
    monkeypatch.setattr(channel, "transport_factory", lambda: transport)
    monkeypatch.setattr(collect, "sleeper_factory", lambda: sleeper)
    monkeypatch.setattr(channel, "sleeper_factory", lambda: sleeper)
    return transport


def _run_cli_json(capsys, argv: list[str]) -> dict:
    code = cli.main(argv)
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    output_lines = captured.out.strip().splitlines()
    assert len(output_lines) == 1
    return json.loads(output_lines[0])


def _init_db(capsys, db_path: Path) -> dict:
    return _run_cli_json(capsys, ["init-db", "--db-path", str(db_path)])


def _run_pipeline_after_init(capsys, db_path: Path, seed_file: Path, out_dir: Path) -> dict:
    return {
        "collect": _run_cli_json(
            capsys,
            [
                "collect",
                "--db-path",
                str(db_path),
                "--seed-file",
                str(seed_file),
                "--limit",
                "5",
            ],
        ),
        "parse": _run_cli_json(
            capsys,
            [
                "parse",
                "--db-path",
                str(db_path),
                "--limit",
                "10",
                "--max-pages",
                "2",
            ],
        ),
        "extract": _run_cli_json(capsys, ["extract", "--db-path", str(db_path)]),
        "score": _run_cli_json(capsys, ["score", "--db-path", str(db_path)]),
        "export": _run_cli_json(
            capsys,
            ["export", "--db-path", str(db_path), "--out-dir", str(out_dir)],
        ),
    }


def _run_full_chain(capsys, db_path: Path, seed_file: Path, out_dir: Path) -> dict:
    result = {"init-db": _init_db(capsys, db_path)}
    result.update(_run_pipeline_after_init(capsys, db_path, seed_file, out_dir))
    return result


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        table: _count(conn, table)
        for table in ("sources", "posts", "leads", "lead_hits", "fetch_log")
    }


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle, delimiter=";"))


def _assert_csv_header(path: Path, expected_header: list[str]) -> None:
    raw = path.read_bytes()
    assert raw.startswith(codecs.BOM_UTF8)
    first_line = raw[len(codecs.BOM_UTF8) :].split(b"\r\n", 1)[0]
    assert first_line == ";".join(expected_header).encode("utf-8")


def _without_last_seen(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    return [
        {column: value for column, value in row.items() if column != "last_seen"}
        for row in rows
    ]


def _assert_mentions_match_hits(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT id, mentions FROM leads").fetchall()
    assert rows
    for lead_id, mentions in rows:
        hits = conn.execute(
            "SELECT COUNT(*) FROM lead_hits WHERE lead_id=?", (lead_id,)
        ).fetchone()[0]
        assert mentions == hits


def test_cli_end_to_end_chain_is_composable_and_idempotent(tmp_path, capsys, fixture_transport):
    db_path = tmp_path / "leads.db"
    export_dir_first = tmp_path / "export-first"
    export_dir_second = tmp_path / "export-second"
    seed_file = tmp_path / "seeds.txt"
    seed_file.write_text("# integration fixture seed\nintseedchan\n", encoding="utf-8")

    first_init = _init_db(capsys, db_path)
    assert first_init["db_path"] == str(db_path.resolve())
    assert first_init["initialized"] is True

    conn = connect(db_path)
    try:
        upsert_source(
            conn,
            username="outboundchan",
            url="https://t.me/outboundchan",
            found_via="manual-seed",
            now="2026-12-01T00:00:00Z",
        )
        set_source_status(conn, "outboundchan", "verified")
        verified_before = conn.execute(
            "SELECT status, first_seen, found_via FROM sources WHERE username='outboundchan'"
        ).fetchone()
    finally:
        conn.close()
    assert verified_before == ("verified", "2026-12-01T00:00:00Z", "manual-seed")

    first = _run_pipeline_after_init(capsys, db_path, seed_file, export_dir_first)

    assert first["collect"]["seeds_processed"] == 1
    assert first["collect"]["seed_pages_ok"] == 1
    assert first["collect"]["candidates_new"] == 5
    assert first["collect"]["candidates_total"] == 5
    assert first["collect"]["requests"] == 4
    assert first["collect"]["skipped"]["invite"] == 1
    assert first["collect"]["skipped"]["service_or_private"] == 2
    assert first["parse"]["posts_new"] == 6
    assert first["parse"]["requests"] == 7
    assert first["extract"]["leads_new"] == 2
    assert first["extract"]["hits_new"] == 2
    assert first["score"]["sources_scored"] == 6
    assert first["score"]["leads_scored"] == 2
    assert first["export"]["sources_rows"] == 6
    assert first["export"]["leads_rows"] == 2

    conn = sqlite3.connect(db_path)
    try:
        counts_first = _counts(conn)
        assert counts_first["posts"] == 6
        assert counts_first["posts"] >= 3
        assert counts_first["leads"] == 2
        assert counts_first["leads"] >= 2
        assert counts_first["lead_hits"] == 2
        assert counts_first["lead_hits"] > 0
        assert counts_first["sources"] == 6

        source_rows = conn.execute(
            "SELECT username, found_via FROM sources"
        ).fetchall()
        assert {row[0] for row in source_rows} == EXPECTED_SOURCES
        found_via = dict(source_rows)
        assert found_via["intseedchan"] == "seed"
        assert found_via["agentone"] == "outbound:intseedchan"
        assert found_via["leaduser"] == "outbound:intseedchan"
        assert found_via["outboundchan"] == "manual-seed"
        assert found_via["tlgrmalpha"] == "tlgrm:crypto"
        assert found_via["tlgrmbeta"] == "tlgrm:crypto"

        assert {row[0] for row in conn.execute("SELECT key FROM leads")} == {
            "u:agentone",
            "u:leaduser",
        }
        _assert_mentions_match_hits(conn)
        post_texts = [row[0] for row in conn.execute("SELECT text FROM posts")]
        assert any("Кассир" in text for text in post_texts)
        assert any("&" in text for text in post_texts)
        network_errors = conn.execute(
            "SELECT COUNT(*) FROM fetch_log WHERE outcome='network_error'"
        ).fetchone()[0]
        assert network_errors == 0
    finally:
        conn.close()

    source_csv_path = export_dir_first / "sources.csv"
    lead_csv_path = export_dir_first / "leads.csv"
    _assert_csv_header(
        source_csv_path,
        ["username", "title", "subscribers", "status", "score", "found_via", "first_seen", "last_seen"],
    )
    _assert_csv_header(
        lead_csv_path,
        [
            "key",
            "type",
            "handle",
            "url",
            "score",
            "status",
            "keywords",
            "geo_tags",
            "strength",
            "mentions",
            "first_seen",
            "last_seen",
            "context",
            "first_source",
        ],
    )
    sources_csv_first = _read_csv_rows(source_csv_path)
    leads_csv_first = _read_csv_rows(lead_csv_path)
    assert len(sources_csv_first) == counts_first["sources"] > 0
    assert len(leads_csv_first) == counts_first["leads"] > 0
    csv_source_usernames = {row["username"] for row in sources_csv_first}
    assert {row["first_source"] for row in leads_csv_first} == {"intseedchan"}
    assert "intseedchan" in csv_source_usernames

    second = _run_full_chain(capsys, db_path, seed_file, export_dir_second)
    assert second["init-db"]["initialized"] is True
    assert second["collect"]["candidates_new"] == 0
    assert second["parse"]["posts_new"] == 0
    assert second["extract"]["leads_new"] == 0
    assert second["extract"]["hits_new"] == 0
    assert second["score"]["sources_scored"] == counts_first["sources"]
    assert second["score"]["leads_scored"] == counts_first["leads"]
    assert second["export"]["sources_rows"] == counts_first["sources"]
    assert second["export"]["leads_rows"] == counts_first["leads"]

    conn = sqlite3.connect(db_path)
    try:
        counts_second = _counts(conn)
        for table in ("sources", "posts", "leads", "lead_hits"):
            assert counts_second[table] == counts_first[table]
        assert counts_second["fetch_log"] > counts_first["fetch_log"]
        _assert_mentions_match_hits(conn)
        verified_after = conn.execute(
            "SELECT status, first_seen, found_via FROM sources WHERE username='outboundchan'"
        ).fetchone()
        assert verified_after == verified_before
        network_errors = conn.execute(
            "SELECT COUNT(*) FROM fetch_log WHERE outcome='network_error'"
        ).fetchone()[0]
        assert network_errors == 0
    finally:
        conn.close()

    sources_csv_second = _read_csv_rows(export_dir_second / "sources.csv")
    leads_csv_second = _read_csv_rows(export_dir_second / "leads.csv")
    assert len(sources_csv_second) == len(sources_csv_first)
    assert len(leads_csv_second) == len(leads_csv_first)
    assert _without_last_seen(sources_csv_second) == _without_last_seen(sources_csv_first)
    assert _without_last_seen(leads_csv_second) == _without_last_seen(leads_csv_first)

    page_two_url = "https://t.me/s/intseedchan?before=101"
    assert fixture_transport.calls.count(page_two_url) == 2
