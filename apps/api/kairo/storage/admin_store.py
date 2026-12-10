"""
What the operator keeps and does: the emergency switches, the record of every admin action,
and the turns users reported as wrong.

One SQLite file for the whole service (`admin.db` in the data directory). Unlike ops.db it is
about people, so each table says what it holds about them:

- `switches` names nobody apart from the admin who last changed one.
- `admin_log` is who did what from the operations pages. An account acted on is recorded by its
  id, never its email, so the log does not keep an address after the account is deleted. Rows
  older than `LOG_RETENTION_DAYS` are deleted.
- `feedback` is a turn a user chose to report: their message, Kairo's reply and their note, with
  their user id. It is in the account's export, it is erased with the account (`forget_user`),
  and rows older than `FEEDBACK_RETENTION_DAYS` are deleted.
"""
from __future__ import annotations

import os
import secrets
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

LOG_RETENTION_DAYS = 365
FEEDBACK_RETENTION_DAYS = 90

# What an admin can turn off without a deploy, and what a user is told while it is off.
SWITCHES: dict[str, str] = {
    "signups": "Kairo is not taking new accounts right now. Please try again later.",
    "demo": "The demo is closed right now. Please try again later.",
    "chat": "Kairo is paused for maintenance. Nothing you have stored is affected. Please try again later.",
    "reminders": "Reminder emails are paused right now. Your tasks keep their due times.",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS switches (
    name       TEXT PRIMARY KEY,
    off        INTEGER NOT NULL,
    changed_at TEXT NOT NULL,
    changed_by TEXT NOT NULL        -- the admin's email
);
CREATE TABLE IF NOT EXISTS admin_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,      -- UTC, ISO 8601
    admin_id    TEXT NOT NULL,
    admin_email TEXT NOT NULL,
    action      TEXT NOT NULL,      -- "stats.view", "account.disable", "switch.off", ...
    target      TEXT NOT NULL,      -- an account id, a switch name or a feedback id; never an email
    detail      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_log_at ON admin_log(at);
CREATE TABLE IF NOT EXISTS feedback (
    id            TEXT PRIMARY KEY,
    at            TEXT NOT NULL,
    user_id       TEXT NOT NULL,
    session_id    TEXT NOT NULL,
    message       TEXT NOT NULL,    -- what the user said
    reply         TEXT NOT NULL,    -- what Kairo answered
    note          TEXT NOT NULL,    -- what the user says was wrong; may be empty
    trace_session TEXT NOT NULL,    -- the `session` value this thread's traces carry (a hash)
    resolved_at   TEXT,
    resolved_by   TEXT
);
CREATE INDEX IF NOT EXISTS idx_feedback_user ON feedback(user_id);
CREATE INDEX IF NOT EXISTS idx_feedback_open ON feedback(resolved_at, at);
"""


@dataclass(frozen=True)
class Admin:
    """Who is acting from the operations pages."""
    id: str
    email: str


@dataclass(frozen=True)
class Switch:
    name: str
    off: bool
    changed_at: Optional[str]     # None for a switch nobody has touched
    changed_by: Optional[str]


@dataclass(frozen=True)
class LogEntry:
    at: str
    admin_email: str
    action: str
    target: str
    detail: str


@dataclass(frozen=True)
class Feedback:
    id: str
    at: str
    user_id: str
    session_id: str
    message: str
    reply: str
    note: str
    trace_session: str
    resolved_at: Optional[str]
    resolved_by: Optional[str]

    def as_json(self) -> dict:
        return asdict(self)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _open(data_dir: str) -> sqlite3.Connection:
    os.makedirs(data_dir, exist_ok=True)
    db = sqlite3.connect(os.path.join(data_dir, "admin.db"), timeout=5)
    db.row_factory = sqlite3.Row
    db.executescript(_SCHEMA)
    return db


# ── Emergency switches ────────────────────────────────────────────────────────

def is_off(data_dir: str, name: str) -> bool:
    """Whether an admin has turned this part of the service off. A switch nobody has set is on."""
    if not os.path.exists(os.path.join(data_dir, "admin.db")):
        return False
    with closing(_open(data_dir)) as db:
        row = db.execute("SELECT off FROM switches WHERE name = ?", (name,)).fetchone()
    return bool(row and row["off"])


def switches(data_dir: str) -> list[Switch]:
    with closing(_open(data_dir)) as db:
        stored = {row["name"]: row for row in db.execute("SELECT * FROM switches")}
    return [Switch(name, bool(stored[name]["off"]), stored[name]["changed_at"], stored[name]["changed_by"])
            if name in stored else Switch(name, False, None, None) for name in SWITCHES]


def set_switch(data_dir: str, name: str, off: bool, admin: Admin) -> Switch:
    if name not in SWITCHES:
        raise KeyError(name)
    at = _now().isoformat()
    with closing(_open(data_dir)) as db, db:
        db.execute("INSERT INTO switches VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                   "off = excluded.off, changed_at = excluded.changed_at, changed_by = excluded.changed_by",
                   (name, int(off), at, admin.email))
        _log(db, admin, "switch.off" if off else "switch.on", name, "")
    return Switch(name, off, at, admin.email)


# ── The record of admin actions ───────────────────────────────────────────────

def _log(db: sqlite3.Connection, admin: Admin, action: str, target: str, detail: str) -> None:
    now = _now()
    db.execute("DELETE FROM admin_log WHERE at < ?", ((now - timedelta(days=LOG_RETENTION_DAYS)).isoformat(),))
    db.execute("INSERT INTO admin_log(at, admin_id, admin_email, action, target, detail) VALUES (?, ?, ?, ?, ?, ?)",
               (now.isoformat(), admin.id, admin.email, action, target, detail))


def record(data_dir: str, admin: Admin, action: str, target: str = "", detail: str = "") -> None:
    """Write down that an admin did something. `target` is an id or a name, never an email."""
    with closing(_open(data_dir)) as db, db:
        _log(db, admin, action, target, detail)


def recent_log(data_dir: str, limit: int = 50) -> list[LogEntry]:
    """The latest admin actions, newest first."""
    with closing(_open(data_dir)) as db:
        rows = db.execute("SELECT at, admin_email, action, target, detail FROM admin_log "
                          "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [LogEntry(**dict(row)) for row in rows]


# ── Turns reported as wrong ───────────────────────────────────────────────────

def add_feedback(data_dir: str, user_id: str, session_id: str, message: str, reply: str, note: str,
                 trace_session: str) -> Feedback:
    now = _now()
    entry = Feedback(id=secrets.token_hex(8), at=now.isoformat(), user_id=user_id, session_id=session_id,
                     message=message, reply=reply, note=note, trace_session=trace_session,
                     resolved_at=None, resolved_by=None)
    with closing(_open(data_dir)) as db, db:
        db.execute("DELETE FROM feedback WHERE at < ?", ((now - timedelta(days=FEEDBACK_RETENTION_DAYS)).isoformat(),))
        db.execute("INSERT INTO feedback VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", tuple(asdict(entry).values()))
    return entry


def list_feedback(data_dir: str, *, resolved: bool = False, limit: int = 50) -> list[Feedback]:
    """Reported turns, newest first: the ones still open, or the ones already resolved."""
    clause = "resolved_at IS NOT NULL" if resolved else "resolved_at IS NULL"
    with closing(_open(data_dir)) as db:
        rows = db.execute(f"SELECT * FROM feedback WHERE {clause} ORDER BY at DESC LIMIT ?", (limit,)).fetchall()
    return [Feedback(**dict(row)) for row in rows]


def open_feedback_count(data_dir: str) -> int:
    with closing(_open(data_dir)) as db:
        return db.execute("SELECT COUNT(*) FROM feedback WHERE resolved_at IS NULL").fetchone()[0]


def resolve_feedback(data_dir: str, feedback_id: str, admin: Admin) -> bool:
    """Mark a reported turn as dealt with. False if there is no open report with this id."""
    with closing(_open(data_dir)) as db, db:
        changed = db.execute("UPDATE feedback SET resolved_at = ?, resolved_by = ? WHERE id = ? AND resolved_at IS NULL",
                             (_now().isoformat(), admin.email, feedback_id)).rowcount == 1
        if changed:
            _log(db, admin, "feedback.resolve", feedback_id, "")
    return changed


def feedback_from(data_dir: str, user_id: str) -> list[dict]:
    """Every turn this user reported, for their export. Who resolved it is the operator's record, not theirs."""
    if not os.path.exists(os.path.join(data_dir, "admin.db")):
        return []
    with closing(_open(data_dir)) as db:
        rows = db.execute("SELECT id, at, session_id, message, reply, note, resolved_at FROM feedback "
                          "WHERE user_id = ? ORDER BY at", (user_id,)).fetchall()
    return [dict(row) for row in rows]


def forget_user(data_dir: str, user_id: str) -> None:
    """Erase what this user reported. Run when their account is deleted."""
    if not os.path.exists(os.path.join(data_dir, "admin.db")):
        return
    with closing(_open(data_dir)) as db, db:
        db.execute("DELETE FROM feedback WHERE user_id = ?", (user_id,))
