"""SQLite schema and upsert contracts for Agents-Parser core."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from os import PathLike

_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def connect(db_path: str | PathLike[str]) -> sqlite3.Connection:
    """Open a project SQLite connection with foreign keys and a >=5s busy timeout."""
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create the schema idempotently and commit it before returning."""
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sources (
                id INTEGER PRIMARY KEY,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                url TEXT NOT NULL,
                title TEXT,
                subscribers INTEGER,
                description TEXT,
                found_via TEXT,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'candidate'
                    CHECK(status IN ('candidate','verified','dead')),
                score REAL NOT NULL DEFAULT 0.0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL REFERENCES sources(id),
                post_id INTEGER NOT NULL,
                date TEXT,
                text TEXT,
                views INTEGER,
                UNIQUE(source_id, post_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY,
                key TEXT NOT NULL UNIQUE,
                type TEXT NOT NULL CHECK(type IN ('channel','bot','user','invite','link')),
                handle TEXT,
                url TEXT,
                first_source_id INTEGER REFERENCES sources(id),
                keywords TEXT NOT NULL DEFAULT '',
                geo_tags TEXT NOT NULL DEFAULT '',
                strength REAL NOT NULL DEFAULT 0.0,
                mentions INTEGER NOT NULL DEFAULT 1,
                context TEXT NOT NULL DEFAULT '',
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'new'
                    CHECK(status IN ('new','contacted','rejected','verified')),
                score REAL NOT NULL DEFAULT 0.0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lead_hits (
                lead_id INTEGER NOT NULL REFERENCES leads(id),
                source_id INTEGER NOT NULL REFERENCES sources(id),
                post_key TEXT NOT NULL,
                ts TEXT NOT NULL,
                PRIMARY KEY (lead_id, source_id, post_key)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fetch_log (
                id INTEGER PRIMARY KEY,
                ts TEXT NOT NULL,
                url TEXT NOT NULL,
                status INTEGER NOT NULL,
                bytes INTEGER NOT NULL DEFAULT 0,
                outcome TEXT NOT NULL CHECK(outcome IN (
                    'ok','http_error','network_error','refused_blocked',
                    'refused_budget','captcha','redirect'
                ))
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS blocked_hosts (
                host TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                reason TEXT NOT NULL
            )
            """
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _iso_utc(now: datetime | str) -> str:
    if isinstance(now, str):
        text = now.strip()
        try:
            parsed = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
        except ValueError as exc:
            raise ValueError(f"now is not a valid ISO8601 timestamp: {now!r}") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
    elif isinstance(now, datetime):
        parsed = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    else:
        raise TypeError("now must be a datetime or an ISO8601 string")
    return parsed.astimezone(timezone.utc).strftime(_TIMESTAMP_FORMAT)


def _normalize_username(username: str) -> str:
    return username.lower()


def upsert_source(
    conn: sqlite3.Connection,
    *,
    username: str,
    url: str,
    title: str | None = None,
    subscribers: int | None = None,
    description: str | None = None,
    found_via: str | None = None,
    now: datetime | str,
) -> int:
    """Insert or update a source; None means "no new data" on update."""
    username = _normalize_username(username)
    seen = _iso_utc(now)
    try:
        row = conn.execute("SELECT id FROM sources WHERE username=?", (username,)).fetchone()
        if row is None:
            cur = conn.execute(
                """
                INSERT INTO sources(
                    username, url, title, subscribers, description, found_via,
                    first_seen, last_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (username, url, title, subscribers, description, found_via, seen, seen),
            )
            source_id = int(cur.lastrowid)
        else:
            source_id = int(row[0])
            assignments = ["last_seen=?"]
            values: list[object] = [seen]
            for column, value in (
                ("title", title),
                ("subscribers", subscribers),
                ("description", description),
            ):
                if value is not None:
                    assignments.append(f"{column}=?")
                    values.append(value)
            values.append(source_id)
            conn.execute(
                f"UPDATE sources SET {', '.join(assignments)} WHERE id=?",
                values,
            )
        conn.commit()
        return source_id
    except Exception:
        conn.rollback()
        raise


def upsert_posts(
    conn: sqlite3.Connection,
    source_id: int,
    posts: list[dict],
    now: datetime | str,
) -> int:
    """Atomically upsert a batch of posts and return the number of new rows."""
    _iso_utc(now)  # validate the timestamp contract even though posts carry their own date
    inserted = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        for post in posts:
            post_id = post.get("post_id")
            existing = conn.execute(
                "SELECT id FROM posts WHERE source_id=? AND post_id=?",
                (source_id, post_id),
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO posts(source_id, post_id, date, text, views)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        source_id,
                        post_id,
                        post.get("date"),
                        post.get("text"),
                        post.get("views"),
                    ),
                )
                inserted += 1
            else:
                conn.execute(
                    """
                    UPDATE posts SET date=?, text=?, views=?
                    WHERE source_id=? AND post_id=?
                    """,
                    (
                        post.get("date"),
                        post.get("text"),
                        post.get("views"),
                        source_id,
                        post_id,
                    ),
                )
        conn.commit()
        return inserted
    except Exception:
        conn.rollback()
        raise


def _merge_csv(existing: str, incoming: str) -> str:
    merged: list[str] = []
    seen: set[str] = set()
    for value in (existing, incoming):
        for item in value.split(","):
            item = item.strip()
            if item and item not in seen:
                seen.add(item)
                merged.append(item)
    return ",".join(merged)


def upsert_lead(
    conn: sqlite3.Connection,
    *,
    key: str,
    type: str,
    handle: str | None = None,
    url: str | None = None,
    first_source_id: int | None = None,
    keywords: str = "",
    geo_tags: str = "",
    strength: float = 0.0,
    context: str = "",
    now: datetime | str,
) -> int:
    """Insert or merge a lead; type upgrades monotonically away from 'link' only."""
    seen = _iso_utc(now)
    context = (context or "")[:200]
    try:
        row = conn.execute(
            "SELECT id, type, keywords, geo_tags, strength, context FROM leads WHERE key=?",
            (key,),
        ).fetchone()
        if row is None:
            cur = conn.execute(
                """
                INSERT INTO leads(
                    key, type, handle, url, first_source_id, keywords, geo_tags,
                    strength, context, first_seen, last_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key,
                    type,
                    handle,
                    url,
                    first_source_id,
                    keywords,
                    geo_tags,
                    strength,
                    context,
                    seen,
                    seen,
                ),
            )
            lead_id = int(cur.lastrowid)
        else:
            lead_id = int(row[0])
            old_type, old_keywords, old_geo_tags, old_strength, old_context = row[1:]
            new_type = type if old_type == "link" and type != "link" else old_type
            new_keywords = _merge_csv(old_keywords, keywords)
            new_geo_tags = _merge_csv(old_geo_tags, geo_tags)
            new_strength = max(float(old_strength), float(strength))
            new_context = old_context if old_context else context
            conn.execute(
                """
                UPDATE leads
                SET last_seen=?, type=?, keywords=?, geo_tags=?, strength=?, context=?
                WHERE id=?
                """,
                (seen, new_type, new_keywords, new_geo_tags, new_strength, new_context, lead_id),
            )
        conn.commit()
        return lead_id
    except Exception:
        conn.rollback()
        raise


def insert_lead_hit(
    conn: sqlite3.Connection,
    *,
    lead_id: int,
    source_id: int,
    post_key: str,
    now: datetime | str,
) -> bool:
    """Insert a lead hit idempotently and maintain leads.mentions from lead_hits."""
    seen = _iso_utc(now)
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO lead_hits(lead_id, source_id, post_key, ts)
            VALUES (?, ?, ?, ?)
            """,
            (lead_id, source_id, post_key, seen),
        )
        is_new = cur.rowcount == 1
        if is_new:
            conn.execute(
                """
                UPDATE leads
                SET mentions=(SELECT COUNT(*) FROM lead_hits WHERE lead_id=?)
                WHERE id=?
                """,
                (lead_id, lead_id),
            )
        conn.commit()
        return is_new
    except Exception:
        conn.rollback()
        raise


def set_source_status(conn: sqlite3.Connection, username: str, status: str) -> None:
    """The only write path for sources.status."""
    try:
        conn.execute(
            "UPDATE sources SET status=? WHERE username=?",
            (status, _normalize_username(username)),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
