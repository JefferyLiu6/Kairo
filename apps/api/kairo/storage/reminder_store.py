"""
The record of reminder emails: which tasks were noticed as due, and what became of each.

One SQLite file for the whole service (`reminders.db` in the data directory), so one pass can
see every account and count what was sent. It is about people, so each table says what it holds:

- `reminders` is one row per task that came due for an account with reminder emails on: the
  account's id, the task's id, when it was due and what happened (sent, missed, and so on). It
  never holds the task's title; that is read from the account's own task list when the email is
  written. A row is deleted `RETENTION_DAYS` after it is settled.
- `checked` is how far each account's tasks have been looked at, so a restart picks up where the
  last pass stopped.
- `off_links` is the link in each email that turns reminder emails off without signing in. Only
  a hash of the link's token is kept, with the account's id. A row is deleted after
  `OFF_LINK_DAYS`.

The reminders are in the account's export, and all three are erased with the account
(`forget_user`).
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

RETENTION_DAYS = 30
OFF_LINK_DAYS = 90

# What became of a reminder that is no longer waiting:
#   sent     the email was handed to the mail provider
#   missed   it could not be sent within the hour after it was due, so it was not sent at all
#   capped   the account, or the whole service, had been sent its limit for the day
#   dropped  by then the task was done, removed or moved, or the account no longer takes reminders
Outcome = Literal["sent", "missed", "capped", "dropped"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    user_id    TEXT NOT NULL,
    task_id    TEXT NOT NULL,
    due        TEXT NOT NULL,       -- the task's due time as stored: the account's local time
    due_at     TEXT NOT NULL,       -- the same moment in UTC, ISO 8601
    status     TEXT NOT NULL,       -- "waiting", or an Outcome
    attempts   INTEGER NOT NULL DEFAULT 0,   -- sends the mail provider did not take
    settled_at TEXT,                -- when it stopped waiting (UTC)
    PRIMARY KEY (user_id, task_id, due)
);
CREATE INDEX IF NOT EXISTS idx_reminders_status ON reminders(status, due_at);
CREATE INDEX IF NOT EXISTS idx_reminders_settled ON reminders(settled_at);
CREATE TABLE IF NOT EXISTS checked (
    user_id TEXT PRIMARY KEY,
    until   TEXT NOT NULL           -- tasks due up to this moment (UTC) have been looked at
);
CREATE TABLE IF NOT EXISTS off_links (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_off_links_user ON off_links(user_id);
"""


@dataclass(frozen=True)
class DueTask:
    """A task that has come due, as the pass found it on an account's list."""
    task_id: str
    due: str                # as the task stores it: "2026-11-12T16:00:00", the account's local time
    due_at: datetime        # that moment, with its timezone


@dataclass(frozen=True)
class Reminder:
    """A task that came due for an account with reminder emails on, and what became of it."""
    user_id: str
    task_id: str
    due: str
    due_at: datetime        # in UTC
    status: str             # "waiting", or an Outcome
    attempts: int
    settled_at: Optional[datetime]


def _open(data_dir: str) -> sqlite3.Connection:
    os.makedirs(data_dir, exist_ok=True)
    db = sqlite3.connect(os.path.join(data_dir, "reminders.db"), timeout=5)
    db.row_factory = sqlite3.Row
    db.executescript(_SCHEMA)
    return db


def _exists(data_dir: str) -> bool:
    return os.path.exists(os.path.join(data_dir, "reminders.db"))


def _utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def _reminder(row: sqlite3.Row) -> Reminder:
    return Reminder(user_id=row["user_id"], task_id=row["task_id"], due=row["due"],
                    due_at=datetime.fromisoformat(row["due_at"]), status=row["status"], attempts=row["attempts"],
                    settled_at=datetime.fromisoformat(row["settled_at"]) if row["settled_at"] else None)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ── How far each account has been looked at ───────────────────────────────────

def checked_until(data_dir: str, user_id: str) -> Optional[datetime]:
    """The moment up to which this account's due tasks have been noticed; None if it was never looked at."""
    with closing(_open(data_dir)) as db:
        row = db.execute("SELECT until FROM checked WHERE user_id = ?", (user_id,)).fetchone()
    return datetime.fromisoformat(row["until"]) if row else None


def notice(data_dir: str, user_id: str, due_tasks: list[DueTask], until: datetime) -> int:
    """Write down the tasks of this account that came due, and that the account has now been
    looked at up to `until`. Both are stored together, so a restart neither skips a task nor
    notices it twice. Returns how many were new."""
    with closing(_open(data_dir)) as db, db:
        new = sum(db.execute("INSERT OR IGNORE INTO reminders(user_id, task_id, due, due_at, status) "
                             "VALUES (?, ?, ?, ?, 'waiting')",
                             (user_id, task.task_id, task.due, _utc(task.due_at))).rowcount
                  for task in due_tasks)
        db.execute("INSERT INTO checked VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET until = excluded.until",
                   (user_id, _utc(until)))
    return new


# ── Reminders waiting to be sent, and what became of them ─────────────────────

def waiting(data_dir: str) -> list[Reminder]:
    """Every reminder noticed and not yet settled, the one due first at the front."""
    with closing(_open(data_dir)) as db:
        rows = db.execute("SELECT * FROM reminders WHERE status = 'waiting' ORDER BY due_at, user_id, task_id").fetchall()
    return [_reminder(row) for row in rows]


def settle(data_dir: str, reminder: Reminder, outcome: Outcome, at: datetime) -> None:
    """Record what became of a waiting reminder. Rows settled long ago are deleted on the way."""
    with closing(_open(data_dir)) as db, db:
        db.execute("UPDATE reminders SET status = ?, settled_at = ? WHERE user_id = ? AND task_id = ? AND due = ? "
                   "AND status = 'waiting'", (outcome, _utc(at), reminder.user_id, reminder.task_id, reminder.due))
        db.execute("DELETE FROM reminders WHERE status != 'waiting' AND settled_at < ?",
                   (_utc(at - timedelta(days=RETENTION_DAYS)),))


def count_refusal(data_dir: str, reminder: Reminder) -> None:
    """The mail provider did not take this one. It stays waiting and is tried again on the next pass."""
    with closing(_open(data_dir)) as db, db:
        db.execute("UPDATE reminders SET attempts = attempts + 1 WHERE user_id = ? AND task_id = ? AND due = ?",
                   (reminder.user_id, reminder.task_id, reminder.due))


def sent_since(data_dir: str, since: datetime, user_id: str = "") -> int:
    """How many reminder emails were sent after `since`: to this account, or to everyone."""
    with closing(_open(data_dir)) as db:
        if user_id:
            row = db.execute("SELECT COUNT(*) FROM reminders WHERE status = 'sent' AND settled_at > ? AND user_id = ?",
                             (_utc(since), user_id)).fetchone()
        else:
            row = db.execute("SELECT COUNT(*) FROM reminders WHERE status = 'sent' AND settled_at > ?",
                             (_utc(since),)).fetchone()
    return int(row[0])


def reminders_of(data_dir: str, user_id: str) -> list[Reminder]:
    """Every reminder on record for this account, the one due first at the front."""
    if not _exists(data_dir):
        return []
    with closing(_open(data_dir)) as db:
        rows = db.execute("SELECT * FROM reminders WHERE user_id = ? ORDER BY due_at, task_id", (user_id,)).fetchall()
    return [_reminder(row) for row in rows]


# ── The link in an email that turns reminder emails off ───────────────────────

def new_off_link(data_dir: str, user_id: str, at: datetime) -> str:
    """A token for one email's turn-off link. Only its hash is stored."""
    token = secrets.token_urlsafe(32)
    with closing(_open(data_dir)) as db, db:
        db.execute("DELETE FROM off_links WHERE created_at < ?", (_utc(at - timedelta(days=OFF_LINK_DAYS)),))
        db.execute("INSERT INTO off_links VALUES (?, ?, ?)", (_hash(token), user_id, _utc(at)))
    return token


def off_link_account(data_dir: str, token: str, at: datetime) -> Optional[str]:
    """The id of the account this turn-off link was sent to; None if the link is unknown or too old.
    A link stays good after it is used: turning off twice changes nothing."""
    if not _exists(data_dir):
        return None
    with closing(_open(data_dir)) as db:
        row = db.execute("SELECT user_id FROM off_links WHERE token_hash = ? AND created_at >= ?",
                         (_hash(token), _utc(at - timedelta(days=OFF_LINK_DAYS)))).fetchone()
    return row["user_id"] if row else None


# ── Erasing ───────────────────────────────────────────────────────────────────

def forget_user(data_dir: str, user_id: str) -> None:
    """Erase everything kept here about this user. Run when their account is deleted."""
    if not _exists(data_dir):
        return
    with closing(_open(data_dir)) as db, db:
        db.execute("DELETE FROM reminders WHERE user_id = ?", (user_id,))
        db.execute("DELETE FROM checked WHERE user_id = ?", (user_id,))
        db.execute("DELETE FROM off_links WHERE user_id = ?", (user_id,))
