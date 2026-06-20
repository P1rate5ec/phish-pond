from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    subject TEXT NOT NULL,
    template TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recipients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    display_name TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient_id INTEGER NOT NULL REFERENCES recipients(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL CHECK(event_type IN ('sent', 'opened', 'clicked')),
    user_agent TEXT,
    ip_address TEXT,
    created_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Campaign:
    id: int
    name: str
    subject: str
    template: str
    created_at: str


@dataclass(frozen=True)
class Recipient:
    id: int
    campaign_id: int
    email: str
    display_name: str
    token: str
    created_at: str


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str | Path) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)


def create_campaign(db_path: str | Path, name: str, subject: str, template: str) -> Campaign:
    init_db(db_path)
    with connect(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO campaigns (name, subject, template, created_at) VALUES (?, ?, ?, ?)",
            (name, subject, template, now_iso()),
        )
        row = conn.execute("SELECT * FROM campaigns WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return Campaign(**dict(row))


def add_recipient(db_path: str | Path, campaign_id: int, email: str, display_name: str) -> Recipient:
    init_db(db_path)
    token = uuid.uuid4().hex
    with connect(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO recipients (campaign_id, email, display_name, token, created_at) VALUES (?, ?, ?, ?, ?)",
            (campaign_id, email, display_name, token, now_iso()),
        )
        row = conn.execute("SELECT * FROM recipients WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return Recipient(**dict(row))


def list_campaigns(db_path: str | Path) -> list[Campaign]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM campaigns ORDER BY created_at DESC").fetchall()
    return [Campaign(**dict(row)) for row in rows]


def get_campaign(db_path: str | Path, campaign_id: int) -> Campaign:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM campaigns WHERE id = ?", (campaign_id,)).fetchone()
    if row is None:
        raise ValueError(f"Campaign #{campaign_id} was not found")
    return Campaign(**dict(row))


def list_recipients(db_path: str | Path, campaign_id: int) -> list[Recipient]:
    init_db(db_path)
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM recipients WHERE campaign_id = ? ORDER BY email", (campaign_id,)).fetchall()
    return [Recipient(**dict(row)) for row in rows]


def find_recipient_by_token(db_path: str | Path, token: str) -> Recipient | None:
    init_db(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM recipients WHERE token = ?", (token,)).fetchone()
    return Recipient(**dict(row)) if row else None


def record_event(db_path: str | Path, token: str, event_type: str, user_agent: str | None = None, ip_address: str | None = None) -> bool:
    recipient = find_recipient_by_token(db_path, token)
    if recipient is None:
        return False
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO events (recipient_id, event_type, user_agent, ip_address, created_at) VALUES (?, ?, ?, ?, ?)",
            (recipient.id, event_type, user_agent, ip_address, now_iso()),
        )
    return True


def campaign_stats(db_path: str | Path) -> list[dict[str, object]]:
    init_db(db_path)
    query = """
    SELECT
      c.id,
      c.name,
      c.subject,
      COUNT(DISTINCT r.id) AS recipients,
      COUNT(CASE WHEN e.event_type = 'sent' THEN 1 END) AS sent,
      COUNT(CASE WHEN e.event_type = 'opened' THEN 1 END) AS opened,
      COUNT(CASE WHEN e.event_type = 'clicked' THEN 1 END) AS clicked
    FROM campaigns c
    LEFT JOIN recipients r ON r.campaign_id = c.id
    LEFT JOIN events e ON e.recipient_id = r.id
    GROUP BY c.id
    ORDER BY c.created_at DESC
    """
    with connect(db_path) as conn:
        rows = conn.execute(query).fetchall()
    return [dict(row) for row in rows]
