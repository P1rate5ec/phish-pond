from __future__ import annotations

import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


# Pragmatic addr-spec check: one @, no spaces/control chars, a dotted domain.
# We are validating operator-supplied training rosters, not parsing RFC 5322 in
# full — the goal is to reject header-injection and obvious typos, not to be a
# mail server. ponytail: regex heuristic; swap for email-validator lib if we
# ever need deliverability-grade checks (MX, IDNA, quoted locals).
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,}$")


class ValidationError(ValueError):
    """Raised for bad operator input so the CLI can print a clean message."""


def validate_email(email: str) -> str:
    """Return a normalized address or raise ValidationError.

    Rejects newlines/control chars explicitly — an address smuggling a ``\\n``
    into an SMTP header is the classic header-injection primitive, and we build
    ``To:`` from this value.
    """
    candidate = (email or "").strip()
    if not candidate or not _EMAIL_RE.match(candidate) or any(ord(c) < 32 for c in candidate):
        raise ValidationError(f"'{email}' is not a valid email address")
    return candidate.lower()


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower()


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
    email = validate_email(email)
    display_name = (display_name or "").strip()
    if not display_name:
        raise ValidationError("display name must not be empty")
    # Check the campaign exists first so the operator gets "Campaign #9 was not
    # found" instead of a raw sqlite FOREIGN KEY IntegrityError.
    get_campaign(db_path, campaign_id)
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


# Cap the roster file so a fat-fingered path (a disk image, a log) can't be
# slurped into memory. 5 MB is ~50k recipients of CSV — far beyond any sane
# awareness campaign. ponytail: raise the cap or stream rows if that ever bites.
MAX_ROSTER_BYTES = 5 * 1024 * 1024


def import_recipients(db_path: str | Path, campaign_id: int, csv_path: str | Path) -> dict[str, object]:
    """Bulk-add recipients from a CSV with ``email`` and ``name`` columns.

    Returns a summary: ``added`` recipients plus ``skipped`` rows with reasons,
    so the operator sees exactly which rows failed validation and why. Invalid
    rows never abort the whole import — one typo shouldn't sink a 500-row roster.
    """
    import csv as _csv

    path = Path(csv_path)
    if not path.is_file():
        raise ValidationError(f"CSV file not found: {csv_path}")
    if path.stat().st_size > MAX_ROSTER_BYTES:
        raise ValidationError(
            f"CSV is larger than {MAX_ROSTER_BYTES // (1024 * 1024)} MB; refusing to load"
        )
    get_campaign(db_path, campaign_id)  # fail fast with a clean message

    added: list[Recipient] = []
    skipped: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = _csv.DictReader(handle)
        # Normalize headers so "Email"/"Display Name"/"name" all work.
        if reader.fieldnames:
            reader.fieldnames = [(f or "").strip().lower() for f in reader.fieldnames]
        for lineno, raw in enumerate(reader, start=2):  # row 1 is the header
            email = (raw.get("email") or "").strip()
            name = (raw.get("name") or raw.get("display_name") or "").strip()
            try:
                added.append(add_recipient(db_path, campaign_id, email, name))
            except ValidationError as exc:
                skipped.append({"line": str(lineno), "email": email, "reason": str(exc)})
    return {"added": added, "skipped": skipped}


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
    # Count DISTINCT recipients per event type, not raw events. A tracking pixel
    # re-fetched five times (mail client prefetch, a curious reload) is still one
    # person who opened — counting raw events produced >100% open rates in the
    # dashboard. Distinct recipients keep every rate in [0, 100].
    query = """
    SELECT
      c.id,
      c.name,
      c.subject,
      COUNT(DISTINCT r.id) AS recipients,
      COUNT(DISTINCT CASE WHEN e.event_type = 'sent' THEN r.id END) AS sent,
      COUNT(DISTINCT CASE WHEN e.event_type = 'opened' THEN r.id END) AS opened,
      COUNT(DISTINCT CASE WHEN e.event_type = 'clicked' THEN r.id END) AS clicked
    FROM campaigns c
    LEFT JOIN recipients r ON r.campaign_id = c.id
    LEFT JOIN events e ON e.recipient_id = r.id
    GROUP BY c.id
    ORDER BY c.created_at DESC
    """
    with connect(db_path) as conn:
        rows = conn.execute(query).fetchall()
    return [dict(row) for row in rows]


def recipient_report(db_path: str | Path, campaign_id: int) -> list[dict[str, object]]:
    """Per-recipient engagement for one campaign, for training follow-up.

    Returns first-seen timestamps for each event type so an operator can see who
    opened/clicked and when. Emails are the operator's own roster; the report is
    for coaching, never for public shaming.
    """
    get_campaign(db_path, campaign_id)
    query = """
    SELECT
      r.id,
      r.email,
      r.display_name,
      MIN(CASE WHEN e.event_type = 'sent'    THEN e.created_at END) AS sent_at,
      MIN(CASE WHEN e.event_type = 'opened'  THEN e.created_at END) AS opened_at,
      MIN(CASE WHEN e.event_type = 'clicked' THEN e.created_at END) AS clicked_at
    FROM recipients r
    LEFT JOIN events e ON e.recipient_id = r.id
    WHERE r.campaign_id = ?
    GROUP BY r.id
    ORDER BY r.email
    """
    with connect(db_path) as conn:
        rows = conn.execute(query, (campaign_id,)).fetchall()
    return [dict(row) for row in rows]
