from datetime import datetime, timezone
from pathlib import Path

from agents_parser import channel, db, extract
from agents_parser.fetch import Fetcher


FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


class FixtureTransport:
    def __init__(self):
        self.urls = []

    def __call__(self, url, *, connect_timeout, read_timeout, max_bytes, user_agent):
        self.urls.append(url)
        if url == "https://t.me/s/testchan":
            return 200, {}, (FIXTURES / "channel_basic.html").read_bytes()
        raise RuntimeError(f"unexpected test URL: {url}")


def test_integration_parse_extract(tmp_path):
    db_path = tmp_path / "leads.db"
    conn = db.connect(db_path)
    db.init_db(conn)
    source_id = db.upsert_source(
        conn,
        username="testchan",
        url="https://t.me/testchan",
        found_via="seed",
        now=NOW,
    )
    transport = FixtureTransport()
    fetcher = Fetcher(
        db_path,
        min_interval_sec=0,
        transport=transport,
        sleeper=lambda seconds: None,
    )

    try:
        first_parse = channel.run_parse(conn, fetcher)
        assert first_parse["sources_ok"] == 1
        assert first_parse["posts_new"] == 3
        assert first_parse["requests"] == 1

        first_extract = extract.run_extract(conn)
        assert first_extract == {"leads_new": 2, "hits_new": 2, "texts_processed": 4}

        assert conn.execute("SELECT COUNT(*) FROM posts WHERE source_id=?", (source_id,)).fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM lead_hits").fetchone()[0] == 2
        keys = {row[0] for row in conn.execute("SELECT key FROM leads")}
        assert keys == {"u:descagent", "u:cashagent"}

        mention_rows = conn.execute(
            """
            SELECT leads.key, leads.mentions,
                   (SELECT COUNT(*) FROM lead_hits WHERE lead_id=leads.id)
            FROM leads
            """
        ).fetchall()
        assert mention_rows and all(mentions == hit_count for _, mentions, hit_count in mention_rows)

        counts_before = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("posts", "leads", "lead_hits")
        }

        second_parse = channel.run_parse(conn, fetcher)
        assert second_parse["sources_ok"] == 1
        assert second_parse["posts_new"] == 0
        assert second_parse["requests"] == 1

        second_extract = extract.run_extract(conn)
        assert second_extract == {"leads_new": 0, "hits_new": 0, "texts_processed": 4}

        counts_after = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("posts", "leads", "lead_hits")
        }
        assert counts_after == counts_before
        assert transport.urls == ["https://t.me/s/testchan", "https://t.me/s/testchan"]
    finally:
        fetcher.close()
        conn.close()
