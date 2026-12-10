import argparse
import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from agents_parser import db
from agents_parser import score as score_module


FIXED_NOW = datetime(2026, 1, 31, 12, 0, 0, tzinfo=timezone.utc)


def iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "leads.db")
    db.init_db(connection)
    yield connection
    connection.close()


def one(connection, query, params=()):
    return connection.execute(query, params).fetchone()


def add_source(connection, username, **kwargs):
    kwargs.setdefault("url", f"https://t.me/{username}")
    kwargs.setdefault("now", FIXED_NOW)
    return db.upsert_source(connection, username=username, **kwargs)


def test_cash_keywords_exact_channel_spec_list():
    assert list(score_module.CASH_KEYWORDS) == [
        "mobcash",
        "cash agent",
        "cash agents",
        "payment agent",
        "payment agents",
        "cashier",
        "cashiers",
        "кассир",
        "кассиры",
        "касса",
        "депозит",
        "депозиты",
        "вывод",
        "выводы",
        "пополнение",
        "пополнения",
        "выплата",
        "выплаты",
        "deposit",
        "deposits",
        "withdrawal",
        "withdrawals",
        "p2p",
        "agent program",
    ]


def test_run_score_exact_return_and_source_formula(conn):
    source_id = add_source(
        conn,
        "formulasource",
        subscribers=999,
        description="cash agent deposit withdrawal",
    )
    db.upsert_posts(
        conn,
        source_id,
        [
            {"post_id": 1, "date": iso(FIXED_NOW - timedelta(days=10)), "text": "old", "views": 1},
            {"post_id": 2, "date": iso(FIXED_NOW - timedelta(days=3)), "text": "fresh", "views": 2},
        ],
        FIXED_NOW,
    )
    lead_one = db.upsert_lead(conn, key="u:leadone", type="user", now=FIXED_NOW)
    lead_two = db.upsert_lead(conn, key="u:leadtwo", type="bot", now=FIXED_NOW)
    for lead_id, post_key in ((lead_one, "10"), (lead_one, "11"), (lead_two, "10")):
        db.insert_lead_hit(conn, lead_id=lead_id, source_id=source_id, post_key=post_key, now=FIXED_NOW)

    result = score_module.run_score(conn, FIXED_NOW)

    assert result == {"sources_scored": 1, "leads_scored": 2}
    expected = (
        math.log10(999 + 1) * 2.0
        + 5.0
        + 3 * 1.5
        + min(2, 20) * 0.5
        + min(3, 50) * 0.1
    )
    assert one(conn, "SELECT score FROM sources WHERE id=?", (source_id,))[0] == pytest.approx(expected)


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(days=7), 5.0),
        (timedelta(days=7, seconds=1), 3.0),
        (timedelta(days=30), 3.0),
        (timedelta(days=30, seconds=1), 1.0),
        (timedelta(days=90), 1.0),
        (timedelta(days=90, seconds=1), 0.0),
    ],
)
def test_source_freshness_boundaries_are_inclusive(conn, age, expected):
    source_id = add_source(conn, "freshnesssource")
    db.upsert_posts(
        conn,
        source_id,
        [{"post_id": 1, "date": iso(FIXED_NOW - age), "text": "post", "views": 1}],
        FIXED_NOW,
    )

    score_module.run_score(conn, FIXED_NOW)

    assert one(conn, "SELECT score FROM sources WHERE id=?", (source_id,))[0] == pytest.approx(expected)


def test_freshness_uses_latest_valid_nonfuture_date_and_ignores_broken_or_future_rows(conn):
    mixed_id = add_source(conn, "mixeddates")
    db.upsert_posts(
        conn,
        mixed_id,
        [
            {"post_id": 1, "date": iso(FIXED_NOW - timedelta(days=2)), "text": "valid", "views": 1},
            {"post_id": 2, "date": "not-a-date", "text": "broken", "views": 1},
            {"post_id": 3, "date": iso(FIXED_NOW + timedelta(days=1)), "text": "future", "views": 1},
            {"post_id": 4, "date": iso(FIXED_NOW - timedelta(days=20)), "text": "older", "views": 1},
        ],
        FIXED_NOW,
    )
    invalid_only_id = add_source(conn, "invalidonly")
    db.upsert_posts(
        conn,
        invalid_only_id,
        [
            {"post_id": 1, "date": "garbage", "text": "broken", "views": 1},
            {"post_id": 2, "date": iso(FIXED_NOW + timedelta(days=1)), "text": "future", "views": 1},
        ],
        FIXED_NOW,
    )
    empty_id = add_source(conn, "noposts")

    score_module.run_score(conn, FIXED_NOW)

    assert one(conn, "SELECT score FROM sources WHERE id=?", (mixed_id,))[0] == pytest.approx(5.0)
    assert one(conn, "SELECT score FROM sources WHERE id=?", (invalid_only_id,))[0] == pytest.approx(0.0)
    assert one(conn, "SELECT score FROM sources WHERE id=?", (empty_id,))[0] == pytest.approx(0.0)


def test_keyword_stuffing_counts_distinct_keywords_and_cap_is_five(conn):
    description = " ".join(
        ["deposit"] * 50 + ["cash agent", "cashier", "withdrawal", "p2p", "mobcash"]
    )
    source_id = add_source(conn, "stuffedsource", description=description)

    score_module.run_score(conn, FIXED_NOW)

    assert one(conn, "SELECT score FROM sources WHERE id=?", (source_id,))[0] == pytest.approx(7.5)


def test_null_description_is_zero_keyword_contribution_not_an_error(conn):
    source_id = add_source(conn, "nulldescription", description=None)

    result = score_module.run_score(conn, FIXED_NOW)

    assert result["sources_scored"] == 1
    assert one(conn, "SELECT score FROM sources WHERE id=?", (source_id,))[0] == pytest.approx(0.0)


def test_leads_part_caps_distinct_leads_at_twenty_and_hits_at_fifty(conn):
    source_id = add_source(conn, "cappedhits")
    lead_ids = []
    for index in range(21):
        lead_ids.append(db.upsert_lead(conn, key=f"u:caplead{index}", type="link", now=FIXED_NOW))
    hits = [(lead_id, source_id, f"p{index}", iso(FIXED_NOW)) for index, lead_id in enumerate(lead_ids)]
    hits.extend((lead_ids[0], source_id, f"extra{index}", iso(FIXED_NOW)) for index in range(30))
    conn.executemany(
        "INSERT INTO lead_hits(lead_id, source_id, post_key, ts) VALUES (?, ?, ?, ?)",
        hits,
    )
    conn.commit()

    score_module.run_score(conn, FIXED_NOW)

    assert one(conn, "SELECT score FROM sources WHERE id=?", (source_id,))[0] == pytest.approx(15.0)


def test_lead_score_formula_geo_bonus_and_caps(conn):
    asian = db.upsert_lead(conn, key="u:asianlead", type="user", now=FIXED_NOW)
    latam = db.upsert_lead(conn, key="u:latamlead", type="user", now=FIXED_NOW)
    global_tags = db.upsert_lead(conn, key="u:globallead", type="user", now=FIXED_NOW)
    untagged = db.upsert_lead(conn, key="u:untaggedlead", type="user", now=FIXED_NOW)
    conn.execute("UPDATE leads SET strength=12, mentions=25, geo_tags=' GCash , pix ' WHERE id=?", (asian,))
    conn.execute("UPDATE leads SET strength=2, mentions=3, geo_tags=' PIX ' WHERE id=?", (latam,))
    conn.execute("UPDATE leads SET strength=1, mentions=1, geo_tags='usdt,bank_transfer' WHERE id=?", (global_tags,))
    conn.execute("UPDATE leads SET strength=0, mentions=1, geo_tags='' WHERE id=?", (untagged,))
    conn.commit()

    score_module.run_score(conn, FIXED_NOW)

    assert one(conn, "SELECT score FROM leads WHERE id=?", (asian,))[0] == pytest.approx(19.0)
    assert one(conn, "SELECT score FROM leads WHERE id=?", (latam,))[0] == pytest.approx(4.9)
    assert one(conn, "SELECT score FROM leads WHERE id=?", (global_tags,))[0] == pytest.approx(1.3)
    assert one(conn, "SELECT score FROM leads WHERE id=?", (untagged,))[0] == pytest.approx(0.3)


def test_run_score_preserves_all_operational_fields_and_updates_only_score(conn):
    source_id = add_source(
        conn,
        "protectedsource",
        title="Protected",
        subscribers=10,
        description="cash agent",
        found_via="seed",
    )
    conn.execute("UPDATE sources SET status='verified' WHERE id=?", (source_id,))
    verified = db.upsert_lead(
        conn,
        key="u:verifiedlead",
        type="user",
        handle="@verifiedlead",
        url="t.me/verifiedlead",
        first_source_id=source_id,
        keywords="cash agent",
        geo_tags="gcash",
        strength=4.0,
        context="first context",
        now=FIXED_NOW,
    )
    contacted = db.upsert_lead(conn, key="u:contactedlead", type="bot", now=FIXED_NOW)
    rejected = db.upsert_lead(conn, key="u:rejectedlead", type="link", now=FIXED_NOW)
    conn.execute("UPDATE leads SET status='verified' WHERE id=?", (verified,))
    conn.execute("UPDATE leads SET status='contacted' WHERE id=?", (contacted,))
    conn.execute("UPDATE leads SET status='rejected' WHERE id=?", (rejected,))
    conn.commit()
    before_sources = conn.execute(
        "SELECT id, username, url, title, subscribers, description, found_via, "
        "first_seen, last_seen, status FROM sources ORDER BY id"
    ).fetchall()
    before_leads = conn.execute(
        "SELECT id, key, type, handle, url, first_source_id, keywords, geo_tags, strength, "
        "mentions, context, first_seen, last_seen, status FROM leads ORDER BY id"
    ).fetchall()

    score_module.run_score(conn, FIXED_NOW)

    after_sources = conn.execute(
        "SELECT id, username, url, title, subscribers, description, found_via, "
        "first_seen, last_seen, status FROM sources ORDER BY id"
    ).fetchall()
    after_leads = conn.execute(
        "SELECT id, key, type, handle, url, first_source_id, keywords, geo_tags, strength, "
        "mentions, context, first_seen, last_seen, status FROM leads ORDER BY id"
    ).fetchall()
    assert after_sources == before_sources
    assert after_leads == before_leads
    assert one(conn, "SELECT score FROM sources WHERE id=?", (source_id,))[0] > 0


def test_same_database_and_reference_time_are_deterministic(conn):
    add_source(conn, "deterministic", subscribers=100, description="cash agent")
    first = score_module.run_score(conn, FIXED_NOW)
    first_scores = conn.execute("SELECT id, score FROM sources ORDER BY id").fetchall()

    second = score_module.run_score(conn, FIXED_NOW)
    second_scores = conn.execute("SELECT id, score FROM sources ORDER BY id").fetchall()

    assert first == second
    assert second_scores == first_scores


def test_run_score_commits_before_return(tmp_path):
    path = tmp_path / "durable-score.db"
    connection = db.connect(path)
    db.init_db(connection)
    add_source(connection, "durablescore", subscribers=100, description="cash agent")

    score_module.run_score(connection, FIXED_NOW)
    connection.close()

    reopened = db.connect(path)
    try:
        assert one(reopened, "SELECT score FROM sources WHERE username='durablescore'")[0] > 0
    finally:
        reopened.close()


def test_same_lead_hits_count_for_each_channel_independently(conn):
    first_source = add_source(conn, "firsthitchannel")
    second_source = add_source(conn, "secondhitchannel")
    lead_id = db.upsert_lead(conn, key="u:sharedlead", type="user", now=FIXED_NOW)
    db.insert_lead_hit(conn, lead_id=lead_id, source_id=first_source, post_key="1", now=FIXED_NOW)
    db.insert_lead_hit(conn, lead_id=lead_id, source_id=first_source, post_key="2", now=FIXED_NOW)
    db.insert_lead_hit(conn, lead_id=lead_id, source_id=second_source, post_key="1", now=FIXED_NOW)

    score_module.run_score(conn, FIXED_NOW)

    assert one(conn, "SELECT score FROM sources WHERE id=?", (first_source,))[0] == pytest.approx(0.7)
    assert one(conn, "SELECT score FROM sources WHERE id=?", (second_source,))[0] == pytest.approx(0.6)


def test_keyword_matching_uses_word_boundaries(conn):
    source_id = add_source(conn, "boundarysource", description="depositary cashierly management")

    score_module.run_score(conn, FIXED_NOW)

    assert one(conn, "SELECT score FROM sources WHERE id=?", (source_id,))[0] == pytest.approx(0.0)


def test_score_register_has_no_side_effects_and_handler_prints_json(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    score_module.register(subparsers)

    args = parser.parse_args(["score"])
    assert args.db_path == "data/leads.db"
    assert callable(args.handler)
    assert not (tmp_path / "data").exists()

    db_path = tmp_path / "real.db"
    connection = db.connect(db_path)
    db.init_db(connection)
    connection.close()
    args = parser.parse_args(["score", "--db-path", str(db_path)])
    assert args.handler(args) == 0
    output = json.loads(capsys.readouterr().out)
    assert output == {"sources_scored": 0, "leads_scored": 0}
