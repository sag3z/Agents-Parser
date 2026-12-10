import argparse
import json
from datetime import datetime, timezone

import pytest

from agents_parser import db, extract


NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "leads.db")
    db.init_db(connection)
    yield connection
    connection.close()


def add_source(connection, username, description=None):
    return db.upsert_source(
        connection,
        username=username,
        url=f"https://t.me/{username}",
        description=description,
        now=NOW,
    )


def test_extract_username_candidate_keyword_gate_and_fields():
    leads = extract.extract_leads("Need payment agent, pm @agentuser now")

    assert len(leads) == 1
    lead = leads[0]
    assert lead.type == "user"
    assert lead.handle == "@agentuser"
    assert lead.url == "t.me/agentuser"
    assert lead.key == "u:agentuser"
    assert lead.keywords == ["payment agent"]
    assert lead.geo_tags == []
    assert lead.strength == 1
    assert "payment agent" in lead.context
    assert "@agentuser" in lead.context


def test_extract_rejects_contact_without_cash_keyword():
    assert extract.extract_leads("pm @agentuser now") == []
    assert extract.extract_leads("cashiering @agentuser") == []


@pytest.mark.parametrize(
    ("text", "expected_type"),
    [
        ("deposit @agentuser", "link"),
        ("deposit pm @agentuser", "user"),
        ("deposit contact @agentuser", "user"),
        ("deposit subscribe @agentuser", "channel"),
        ("deposit channel pm @agentuser", "channel"),
        ("deposit @cashbot", "bot"),
    ],
)
def test_extract_type_ladder(text, expected_type):
    leads = extract.extract_leads(text)
    assert len(leads) == 1
    assert leads[0].type == expected_type


def test_extract_invite_candidate_key_hash_case_and_type():
    leads = extract.extract_leads("cash agent invite https://t.me/+AbCDef")

    assert len(leads) == 1
    assert leads[0].type == "invite"
    assert leads[0].key == "i:AbCDef"
    assert leads[0].handle is None
    assert leads[0].url == "t.me/+AbCDef"


def test_extract_post_link_uses_channel_username_key():
    leads = extract.extract_leads("cashier https://t.me/somechan/123")

    assert len(leads) == 1
    assert leads[0].key == "u:somechan"
    assert leads[0].handle == "@somechan"
    assert leads[0].url == "t.me/somechan/123"


def test_extract_service_and_private_links_are_not_leads():
    text = "cashier https://t.me/share/url?url=x and https://t.me/c/12345/67"
    assert extract.extract_leads(text) == []


def test_extract_geo_tags_aliases_word_boundaries_and_strength():
    leads = extract.extract_leads("payment agent supports PIX and bank transfer @agentuser")

    assert len(leads) == 1
    assert leads[0].keywords == ["payment agent"]
    assert leads[0].geo_tags == ["pix", "bank_transfer"]
    assert leads[0].strength == 2

    no_geo = extract.extract_leads("payment agent pixel wireless @agentuser")
    assert no_geo[0].geo_tags == []
    assert no_geo[0].strength == 1

    alias = extract.extract_leads("payment agent wire and банковский перевод @agentuser")
    assert alias[0].geo_tags == ["bank_transfer"]


def test_extract_multiple_cash_keywords_are_distinct_and_ordered():
    leads = extract.extract_leads("cashier deposit withdrawal @agentuser")

    assert leads[0].keywords == ["cashier", "deposit", "withdrawal"]
    assert leads[0].strength == 3


def test_extract_tg_resolve_window_uses_raw_match_positions():
    link = "tg://resolve?domain=agentuser"
    included = "cashier " + "x" * 111 + " "
    assert len(included) == 120
    leads = extract.extract_leads(included + link)
    assert len(leads) == 1
    assert leads[0].key == "u:agentuser"
    assert link in leads[0].context

    excluded = "cashier " + "x" * 112 + " "
    assert len(excluded) == 121
    assert extract.extract_leads(excluded + link) == []


def test_extract_multiple_contacts_have_independent_windows():
    gap = "x" * 300
    text = f"cashier @firstagent {gap} deposit @secondagent"
    leads = extract.extract_leads(text)

    assert [lead.key for lead in leads] == ["u:firstagent", "u:secondagent"]
    assert leads[0].keywords == ["cashier"]
    assert leads[1].keywords == ["deposit"]
    assert "@secondagent" not in leads[0].context
    assert "@firstagent" not in leads[1].context


def test_extract_context_is_truncated_at_word_boundary_within_200_chars():
    text = "pre " * 40 + "deposit @agentuser " + "word " * 80
    leads = extract.extract_leads(text)

    assert len(leads) == 1
    assert len(leads[0].context) <= 200
    assert len(leads[0].context) > 150
    assert not leads[0].context.endswith(("w", "wo", "wor"))


def test_extract_emoji_rtl_and_entities_do_not_crash_and_are_not_unescaped():
    text = "\u202e💥 cashier &amp;amp; @agentuser 💥"
    leads = extract.extract_leads(text)

    assert len(leads) == 1
    assert "&amp;amp;" in leads[0].context


def test_run_extract_processes_description_then_posts_deterministically_and_idempotently(conn):
    source_one = add_source(conn, "sourceone", description="cash agent @descagent")
    source_two = add_source(conn, "sourcetwo")
    db.upsert_posts(
        conn,
        source_one,
        [
            {"post_id": 2, "date": None, "text": "no useful text", "views": None},
            {"post_id": 1, "date": None, "text": "deposit @postagent", "views": None},
        ],
        NOW,
    )
    db.upsert_posts(
        conn,
        source_two,
        [{"post_id": 5, "date": None, "text": "cashier pm @descagent", "views": None}],
        NOW,
    )

    first = extract.run_extract(conn)

    assert first == {"leads_new": 2, "hits_new": 3, "texts_processed": 4}
    rows = {
        row[0]: row[1:]
        for row in conn.execute(
            "SELECT key, type, first_source_id, keywords, mentions, context FROM leads"
        )
    }
    assert set(rows) == {"u:descagent", "u:postagent"}
    assert rows["u:descagent"][0] == "user"
    assert rows["u:descagent"][1] == source_one
    assert rows["u:descagent"][3] == 2
    assert set(rows["u:descagent"][2].split(",")) == {"cash agent", "cashier"}
    assert rows["u:descagent"][4]

    hits = conn.execute(
        "SELECT lead_id, source_id, post_key FROM lead_hits ORDER BY source_id, post_key"
    ).fetchall()
    assert len(hits) == 3
    assert any(hit[1] == source_one and hit[2] == "desc" for hit in hits)
    assert any(hit[1] == source_one and hit[2] == "1" for hit in hits)
    assert any(hit[1] == source_two and hit[2] == "5" for hit in hits)

    counts_before = {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("leads", "lead_hits")
    }
    second = extract.run_extract(conn)
    assert second == {"leads_new": 0, "hits_new": 0, "texts_processed": 4}
    counts_after = {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("leads", "lead_hits")
    }
    assert counts_after == counts_before


def test_run_extract_processes_sources_in_id_order_for_first_source(conn):
    first_source = add_source(conn, "aaaafirst")
    second_source = add_source(conn, "zzzzsecond")
    db.upsert_posts(
        conn,
        second_source,
        [{"post_id": 1, "date": None, "text": "cashier @sharedagent", "views": None}],
        NOW,
    )
    db.upsert_posts(
        conn,
        first_source,
        [{"post_id": 1, "date": None, "text": "cashier @sharedagent", "views": None}],
        NOW,
    )

    outcome = extract.run_extract(conn)

    assert outcome["leads_new"] == 1
    row = conn.execute("SELECT first_source_id, mentions FROM leads WHERE key='u:sharedagent'").fetchone()
    assert row == (first_source, 2)


def test_register_extract_command_without_side_effects(tmp_path, monkeypatch, capsys):
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    extract.register(subparsers)

    args = parser.parse_args(["extract", "--db-path", str(tmp_path / "leads.db")])
    assert args.db_path.endswith("leads.db")
    assert callable(args.handler)

    monkeypatch.setattr(extract, "run_extract", lambda conn: {"leads_new": 1, "hits_new": 2, "texts_processed": 3})
    assert args.handler(args) == 0
    assert json.loads(capsys.readouterr().out) == {"leads_new": 1, "hits_new": 2, "texts_processed": 3}
