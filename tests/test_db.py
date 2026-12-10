import re
import sqlite3
from datetime import datetime, timezone

import pytest

from agents_parser import db


def at(hour=0, minute=0, second=0):
    return datetime(2026, 1, 2, hour, minute, second, tzinfo=timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "leads.db")
    db.init_db(connection)
    yield connection
    connection.close()


def one(connection, query, params=()):
    return connection.execute(query, params).fetchone()


def test_init_db_schema_pragmas_and_idempotency(tmp_path):
    path = tmp_path / "leads.db"
    connection = db.connect(path)
    db.init_db(connection)
    db.init_db(connection)

    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    assert tables == {"sources", "posts", "leads", "lead_hits", "fetch_log", "blocked_hosts"}
    assert one(connection, "PRAGMA foreign_keys")[0] == 1
    assert one(connection, "PRAGMA busy_timeout")[0] >= 5000

    connection.close()
    # init_db commits internally: closing without an explicit commit does not lose the schema.
    reopened = db.connect(path)
    assert one(reopened, "SELECT COUNT(*) FROM sqlite_master WHERE type='table'")[0] >= 6
    reopened.close()


def test_upsert_source_update_semantics_and_protected_fields(conn):
    first = at(1)
    second = at(2)
    source_id = db.upsert_source(
        conn,
        username="ExampleChannel",
        url="https://t.me/examplechannel",
        title="Old title",
        subscribers=100,
        description="old description",
        found_via="seed",
        now=first,
    )
    db.set_source_status(conn, "examplechannel", "verified")

    updated_id = db.upsert_source(
        conn,
        username="EXAMPLECHANNEL",
        url="https://t.me/changed-url-must-not-win",
        title=None,
        subscribers=200,
        description=None,
        found_via="other",
        now=second,
    )

    assert updated_id == source_id
    row = one(
        conn,
        "SELECT id, username, url, title, subscribers, description, found_via, "
        "first_seen, last_seen, status, score FROM sources",
    )
    assert row == (
        source_id,
        "examplechannel",
        "https://t.me/examplechannel",
        "Old title",
        200,
        "old description",
        "seed",
        iso(first),
        iso(second),
        "verified",
        0.0,
    )
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", row[7])
    assert one(conn, "SELECT COUNT(*) FROM sources")[0] == 1


def test_upsert_source_none_does_not_erase_but_new_values_overwrite(conn):
    db.upsert_source(
        conn,
        username="channelexample",
        url="https://t.me/channelexample",
        title="title",
        subscribers=10,
        description="desc",
        now=at(1),
    )
    db.upsert_source(
        conn,
        username="channelexample",
        url="https://t.me/channelexample",
        title=None,
        subscribers=None,
        description=None,
        now=at(2),
    )
    assert one(conn, "SELECT title, subscribers, description FROM sources") == ("title", 10, "desc")

    db.upsert_source(
        conn,
        username="channelexample",
        url="https://t.me/channelexample",
        title="new title",
        subscribers=20,
        description="new desc",
        now=at(3),
    )
    assert one(conn, "SELECT title, subscribers, description FROM sources") == (
        "new title",
        20,
        "new desc",
    )


def test_upsert_posts_atomic_rollback_when_one_post_is_bad(conn):
    source_id = db.upsert_source(
        conn, username="postsource", url="https://t.me/postsource", now=at(1)
    )
    batch = [
        {"post_id": 1, "date": "2026-01-01T00:00:00Z", "text": "ok", "views": 10},
        {"post_id": None, "date": "2026-01-01T00:01:00Z", "text": "broken", "views": 11},
    ]

    with pytest.raises(sqlite3.IntegrityError):
        db.upsert_posts(conn, source_id, batch, at(2))

    assert one(conn, "SELECT COUNT(*) FROM posts WHERE source_id=?", (source_id,))[0] == 0


def test_upsert_posts_overlap_and_batch_duplicates_update_idempotently(conn):
    source_id = db.upsert_source(
        conn, username="postsource", url="https://t.me/postsource", now=at(1)
    )
    first_count = db.upsert_posts(
        conn,
        source_id,
        [
            {"post_id": 1, "date": "d1", "text": "first", "views": 1},
            {"post_id": 1, "date": "d1b", "text": "batch duplicate wins", "views": 2},
            {"post_id": 2, "date": "d2", "text": "second", "views": 3},
        ],
        at(2),
    )
    assert first_count == 2
    assert one(conn, "SELECT text, views FROM posts WHERE post_id=1") == (
        "batch duplicate wins",
        2,
    )

    second_count = db.upsert_posts(
        conn,
        source_id,
        [
            {"post_id": 2, "date": "d2-new", "text": "second updated", "views": 30},
            {"post_id": 3, "date": "d3", "text": "third", "views": 4},
        ],
        at(3),
    )
    assert second_count == 1
    assert one(conn, "SELECT COUNT(*) FROM posts")[0] == 3
    assert one(conn, "SELECT date, text, views FROM posts WHERE post_id=2") == (
        "d2-new",
        "second updated",
        30,
    )


def test_upsert_posts_empty_batch_is_successful_noop(conn):
    source_id = db.upsert_source(
        conn, username="postsource", url="https://t.me/postsource", now=at(1)
    )
    assert db.upsert_posts(conn, source_id, [], at(2)) == 0


def test_upsert_lead_identity_type_upgrade_and_merge_semantics(conn):
    source_id = db.upsert_source(
        conn, username="leadsource", url="https://t.me/leadsource", now=at(1)
    )
    lead_id = db.upsert_lead(
        conn,
        key="u:contactname",
        type="link",
        handle="@contactname",
        url="t.me/contactname",
        first_source_id=source_id,
        keywords="cash agent,pix",
        geo_tags="pix",
        strength=2.0,
        context="first context",
        now=at(1),
    )
    same_id = db.upsert_lead(
        conn,
        key="u:contactname",
        type="bot",
        handle="@changed-must-not-win",
        url="changed-must-not-win",
        first_source_id=None,
        keywords="pix,deposit",
        geo_tags="pix,upi",
        strength=1.0,
        context="must not replace",
        now=at(2),
    )

    assert same_id == lead_id
    row = one(
        conn,
        "SELECT type, handle, url, first_source_id, keywords, geo_tags, strength, context, "
        "first_seen, last_seen, status, score, mentions FROM leads",
    )
    assert row == (
        "bot",
        "@contactname",
        "t.me/contactname",
        source_id,
        "cash agent,pix,deposit",
        "pix,upi",
        2.0,
        "first context",
        iso(at(1)),
        iso(at(2)),
        "new",
        0.0,
        1,
    )
    assert one(conn, "SELECT COUNT(*) FROM leads")[0] == 1

    # A later weaker classification never downgrades the first non-link type.
    db.upsert_lead(conn, key="u:contactname", type="link", now=at(3))
    assert one(conn, "SELECT type FROM leads")[0] == "bot"

    # The reverse order is stable too: link can upgrade once, then never downgrades.
    db.upsert_lead(conn, key="u:reversecontact", type="link", now=at(1))
    db.upsert_lead(conn, key="u:reversecontact", type="bot", now=at(2))
    db.upsert_lead(conn, key="u:reversecontact", type="link", now=at(3))
    assert one(conn, "SELECT type FROM leads WHERE key='u:reversecontact'")[0] == "bot"


def test_upsert_lead_invite_key_is_case_sensitive_and_never_null(conn):
    first = db.upsert_lead(conn, key="i:AbCdef", type="invite", now=at(1))
    same = db.upsert_lead(conn, key="i:AbCdef", type="invite", now=at(2))
    other = db.upsert_lead(conn, key="i:abcdef", type="invite", now=at(3))

    assert same == first
    assert other != first
    rows = conn.execute("SELECT key FROM leads ORDER BY key").fetchall()
    assert rows == [("i:AbCdef",), ("i:abcdef",)]
    assert all(row[0] for row in rows)


def test_upsert_lead_empty_context_does_not_erase_nonempty_and_context_is_capped(conn):
    long_context = "x" * 250
    lead_id = db.upsert_lead(
        conn, key="u:contextlead", type="link", context=long_context, now=at(1)
    )
    assert len(one(conn, "SELECT context FROM leads")[0]) == 200

    db.upsert_lead(conn, key="u:contextlead", type="link", context="", now=at(2))
    assert len(one(conn, "SELECT context FROM leads WHERE id=?", (lead_id,))[0]) == 200

    db.upsert_lead(conn, key="u:emptyfirst", type="link", context="", now=at(1))
    db.upsert_lead(conn, key="u:emptyfirst", type="link", context="later context", now=at(2))
    assert one(conn, "SELECT context FROM leads WHERE key='u:emptyfirst'")[0] == "later context"


def test_insert_lead_hit_idempotency_and_mentions_count(conn):
    source_id = db.upsert_source(
        conn, username="hitsource", url="https://t.me/hitsource", now=at(1)
    )
    lead_id = db.upsert_lead(conn, key="u:hitlead", type="link", now=at(1))

    assert db.insert_lead_hit(conn, lead_id=lead_id, source_id=source_id, post_key="10", now=at(2))
    assert not db.insert_lead_hit(
        conn, lead_id=lead_id, source_id=source_id, post_key="10", now=at(3)
    )
    assert one(conn, "SELECT COUNT(*) FROM lead_hits")[0] == 1
    assert one(conn, "SELECT mentions FROM leads WHERE id=?", (lead_id,))[0] == 1

    assert db.insert_lead_hit(conn, lead_id=lead_id, source_id=source_id, post_key="desc", now=at(4))
    assert one(conn, "SELECT COUNT(*) FROM lead_hits")[0] == 2
    assert one(conn, "SELECT mentions FROM leads WHERE id=?", (lead_id,))[0] == 2


def test_write_functions_commit_before_return(tmp_path):
    path = tmp_path / "leads.db"
    connection = db.connect(path)
    db.init_db(connection)
    source_id = db.upsert_source(
        connection, username="durable", url="https://t.me/durable", now=at(1)
    )

    # Deliberately close without commit: durability must already be guaranteed.
    connection.close()
    reopened = db.connect(path)
    assert one(reopened, "SELECT id, username FROM sources") == (source_id, "durable")
    reopened.close()
