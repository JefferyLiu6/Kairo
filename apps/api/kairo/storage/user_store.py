"""User identity, session, and thread persistence (users.db)."""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional


@dataclass
class User:
    id: str
    email: str
    display_name: str
    is_demo: bool = False
    credits_remaining: int = 0
    is_beta: bool = False


@dataclass
class AuthSession:
    id: str
    user_id: str
    expires_at: str


@dataclass
class ChatThread:
    id: str
    user_id: str
    title: Optional[str]
    created_at: str
    last_active_at: str


# ── DB path ───────────────────────────────────────────────────────────────────

def _users_db_path(data_dir: str) -> str:
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "users.db")


# ── Schema ────────────────────────────────────────────────────────────────────

_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id              TEXT PRIMARY KEY,
    email           TEXT UNIQUE NOT NULL,
    password_hash   TEXT NOT NULL,
    display_name    TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    is_demo         INTEGER NOT NULL DEFAULT 0,
    demo_expires_at TEXT,
    credits_remaining INTEGER NOT NULL DEFAULT 10,
    credits_reset_on TEXT,
    disabled_at     TEXT,           -- set while an admin has the account disabled
    timezone        TEXT,           -- the IANA zone the account's browser last reported
    reminders_on_at TEXT,           -- when reminder emails were turned on; NULL while they are off
    is_beta         INTEGER NOT NULL DEFAULT 0,  -- a beta tester: invited by an admin, with the larger daily allowance
    reminders_off_told INTEGER NOT NULL DEFAULT 0  -- a reply has said that reminder emails are off for this account
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    id           TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash   TEXT UNIQUE NOT NULL,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_threads (
    id             TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title          TEXT,
    created_at     TEXT NOT NULL,
    last_active_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_sessions_token_hash ON auth_sessions(token_hash);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_id    ON auth_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_chat_threads_user_id     ON chat_threads(user_id);

CREATE TABLE IF NOT EXISTS invites (
    id         TEXT PRIMARY KEY,        -- what the admin log and a revoke name it by
    email      TEXT UNIQUE NOT NULL,    -- who it is for: the account it makes has this address and no other
    token_hash TEXT UNIQUE NOT NULL,    -- the link's token is never stored
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_by TEXT NOT NULL            -- the admin's email
);
"""


def init_users_db(data_dir: str) -> None:
    conn = sqlite3.connect(_users_db_path(data_dir))
    conn.executescript(_SCHEMA)
    from kairo.storage.identity import SCHEMA as identity_schema
    conn.executescript(identity_schema)
    # Additive migrations for existing databases.
    for stmt in (
        "ALTER TABLE users ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN demo_expires_at TEXT",
        "ALTER TABLE users ADD COLUMN credits_remaining INTEGER NOT NULL DEFAULT 10",
        "ALTER TABLE users ADD COLUMN credits_reset_on TEXT",
        "ALTER TABLE users ADD COLUMN disabled_at TEXT",
        "ALTER TABLE users ADD COLUMN timezone TEXT",
        "ALTER TABLE users ADD COLUMN reminders_on_at TEXT",
        "ALTER TABLE users ADD COLUMN is_beta INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN reminders_off_told INTEGER NOT NULL DEFAULT 0",
    ):
        try:
            conn.execute(stmt)
            conn.commit()
        except sqlite3.OperationalError:
            pass
    conn.execute(
        "UPDATE users SET credits_remaining = ? "
        "WHERE is_demo = 1 AND credits_remaining > ?",
        (DEMO_INITIAL_CREDITS, DEMO_INITIAL_CREDITS),
    )
    conn.commit()
    conn.close()


def _conn(data_dir: str) -> sqlite3.Connection:
    db = sqlite3.connect(_users_db_path(data_dir))
    db.execute("PRAGMA foreign_keys=ON")
    db.row_factory = sqlite3.Row
    return db


# ── Helpers ───────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return secrets.token_hex(16)


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


DEMO_INITIAL_CREDITS = 12
DEFAULT_USER_DAILY_CREDITS = 25
DEFAULT_BETA_DAILY_CREDITS = 100


def _daily(setting: str, default: int) -> int:
    raw = os.environ.get(setting, "").strip()
    try:
        return max(0, int(raw)) if raw else default
    except ValueError:
        return default


def user_daily_credits() -> int:
    """Chat turns a registered account gets each UTC day (USER_DAILY_CREDITS)."""
    return _daily("USER_DAILY_CREDITS", DEFAULT_USER_DAILY_CREDITS)


def beta_daily_credits() -> int:
    """Chat turns a beta tester gets each UTC day (BETA_DAILY_CREDITS): an account an admin invited
    or marked as one."""
    return _daily("BETA_DAILY_CREDITS", DEFAULT_BETA_DAILY_CREDITS)


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _refill_daily_credits(db: sqlite3.Connection, user_id: str) -> None:
    """Refill a registered account the first time it is seen on a new UTC day.

    A demo account is never refilled. A row from before the column existed has no
    date, so it is refilled the next time it is seen.
    """
    today = _today()
    db.execute(
        "UPDATE users SET credits_remaining = CASE WHEN COALESCE(is_beta, 0) = 1 THEN ? ELSE ? END, "
        "credits_reset_on = ? "
        "WHERE id = ? AND is_demo = 0 AND (credits_reset_on IS NULL OR credits_reset_on < ?)",
        (beta_daily_credits(), user_daily_credits(), today, user_id, today),
    )


# ── User CRUD ─────────────────────────────────────────────────────────────────


def create_user(data_dir: str, email: str, password: str, display_name: str) -> User:
    from argon2 import PasswordHasher
    ph = PasswordHasher()
    password_hash = ph.hash(password)
    uid = _new_id()
    now = _now()
    credits = user_daily_credits()
    with _conn(data_dir) as db:
        db.execute(
            "INSERT INTO users "
            "(id, email, password_hash, display_name, created_at, updated_at, "
            "credits_remaining, credits_reset_on) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (uid, email.lower().strip(), password_hash, display_name, now, now, credits, _today()),
        )
    return User(
        id=uid,
        email=email.lower().strip(),
        display_name=display_name,
        credits_remaining=credits,
    )


def get_user_by_email(data_dir: str, email: str) -> Optional[User]:
    with _conn(data_dir) as db:
        row = db.execute(
            "SELECT id, email, display_name, COALESCE(is_demo, 0) as is_demo, "
            "COALESCE(credits_remaining, 0) as credits_remaining "
            "FROM users WHERE email = ?",
            (email.lower().strip(),),
        ).fetchone()
    if row is None:
        return None
    return User(
        id=row["id"], email=row["email"], display_name=row["display_name"],
        is_demo=bool(row["is_demo"]), credits_remaining=int(row["credits_remaining"]),
    )


def get_user_by_id(data_dir: str, user_id: str) -> Optional[User]:
    with _conn(data_dir) as db:
        row = db.execute(
            "SELECT id, email, display_name, COALESCE(is_demo, 0) as is_demo, "
            "COALESCE(credits_remaining, 0) as credits_remaining "
            "FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        return None
    return User(
        id=row["id"], email=row["email"], display_name=row["display_name"],
        is_demo=bool(row["is_demo"]), credits_remaining=int(row["credits_remaining"]),
    )


def verify_password(data_dir: str, email: str, password: str) -> Optional[User]:
    """Return User if credentials are valid, else None."""
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError, VerificationError
    try:
        from argon2.exceptions import InvalidHashError
    except ImportError:
        from argon2.exceptions import InvalidHash as InvalidHashError  # type: ignore[attr-defined]
    with _conn(data_dir) as db:
        row = db.execute(
            "SELECT id, email, password_hash, display_name, COALESCE(is_demo, 0) as is_demo, "
            "COALESCE(credits_remaining, 0) as credits_remaining "
            "FROM users WHERE email = ?",
            (email.lower().strip(),),
        ).fetchone()
    if row is None:
        return None
    ph = PasswordHasher()
    try:
        ph.verify(row["password_hash"], password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return None
    return User(
        id=row["id"], email=row["email"], display_name=row["display_name"],
        is_demo=bool(row["is_demo"]), credits_remaining=int(row["credits_remaining"]),
    )


def user_created_at(data_dir: str, user_id: str) -> Optional[str]:
    """When the account was created (UTC, ISO 8601), or None if there is no such account."""
    with _conn(data_dir) as db:
        row = db.execute("SELECT created_at FROM users WHERE id = ?", (user_id,)).fetchone()
    return row["created_at"] if row else None


@dataclass
class AccountRecord:
    """An account as the operator sees it: who and how it stands, and nothing it stored."""
    id: str
    email: str
    display_name: str
    created_at: str
    is_demo: bool
    disabled_at: Optional[str]      # when an admin disabled it; None while it can sign in
    credits_remaining: int
    last_seen_at: Optional[str]     # the latest use of any live session; None when signed out everywhere
    threads: int
    is_beta: bool                   # a beta tester, with the larger daily allowance


def account_record(data_dir: str, *, email: str = "", user_id: str = "") -> Optional[AccountRecord]:
    """The account with exactly this email, or this id; None if there is none."""
    column, value = ("id", user_id) if user_id else ("email", email.lower().strip())
    with _conn(data_dir) as db:
        row = db.execute(
            "SELECT u.id, u.email, u.display_name, u.created_at, COALESCE(u.is_demo, 0) AS is_demo, u.disabled_at, "
            "       COALESCE(u.credits_remaining, 0) AS credits_remaining, COALESCE(u.is_beta, 0) AS is_beta, "
            "       (SELECT MAX(last_seen_at) FROM auth_sessions WHERE user_id = u.id) AS last_seen_at, "
            "       (SELECT COUNT(*) FROM chat_threads WHERE user_id = u.id) AS threads "
            f"FROM users u WHERE u.{column} = ?", (value,),
        ).fetchone()
    if row is None:
        return None
    return AccountRecord(id=row["id"], email=row["email"], display_name=row["display_name"],
                         created_at=row["created_at"], is_demo=bool(row["is_demo"]), disabled_at=row["disabled_at"],
                         credits_remaining=int(row["credits_remaining"]), last_seen_at=row["last_seen_at"],
                         threads=int(row["threads"]), is_beta=bool(row["is_beta"]))


def set_account_disabled(data_dir: str, user_id: str, disabled: bool) -> bool:
    """Disable an account, signing it out everywhere, or let it sign in again. Nothing it stored
    is touched. False if there is no such account."""
    with _conn(data_dir) as db:
        changed = db.execute("UPDATE users SET disabled_at = ?, updated_at = ? WHERE id = ?",
                             (_now() if disabled else None, _now(), user_id)).rowcount == 1
        if changed and disabled:
            db.execute("DELETE FROM auth_sessions WHERE user_id = ?", (user_id,))
    return changed


# ── Reminder emails ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ReminderSettings:
    """What an account has chosen about reminder emails, and the zone its times are read in."""
    on_since: Optional[datetime]    # when reminder emails were turned on; None while they are off
    timezone: Optional[str]         # the IANA zone the account's browser last reported; None if never seen
    is_demo: bool

    @property
    def on(self) -> bool:
        return self.on_since is not None


@dataclass(frozen=True)
class ReminderAccount:
    """An account that is to be sent reminder emails."""
    id: str
    email: str
    on_since: datetime
    timezone: Optional[str]


def reminder_settings(data_dir: str, user_id: str) -> Optional[ReminderSettings]:
    """The account's reminder settings; None if there is no such account."""
    if not os.path.exists(os.path.join(data_dir, "users.db")):
        return None             # a caller with no accounts at all (a script, a test) is not given an empty database
    with _conn(data_dir) as db:
        row = db.execute("SELECT reminders_on_at, timezone, COALESCE(is_demo, 0) AS is_demo FROM users WHERE id = ?",
                         (user_id,)).fetchone()
    if row is None:
        return None
    on_since = datetime.fromisoformat(row["reminders_on_at"]) if row["reminders_on_at"] else None
    return ReminderSettings(on_since=on_since, timezone=row["timezone"], is_demo=bool(row["is_demo"]))


def set_reminders(data_dir: str, user_id: str, on: bool) -> bool:
    """Turn the account's reminder emails on or off. Turning them on when they are on keeps the
    time they were first turned on. False if there is no such account."""
    with _conn(data_dir) as db:
        if on:
            # Turned off again later, the account is told once more that no email will come.
            return db.execute("UPDATE users SET reminders_on_at = COALESCE(reminders_on_at, ?), "
                              "reminders_off_told = 0, updated_at = ? WHERE id = ?",
                              (_now(), _now(), user_id)).rowcount == 1
        return db.execute("UPDATE users SET reminders_on_at = NULL, updated_at = ? WHERE id = ?",
                          (_now(), user_id)).rowcount == 1


def tell_reminders_off_once(data_dir: str, user_id: str) -> bool:
    """Whether a reply should say now that no reminder email will be sent for this account. True
    the first time it is asked, and never again until reminder emails have been on and off again:
    said in every reply, it is noise to someone who has chosen not to have them."""
    with _conn(data_dir) as db:
        return db.execute("UPDATE users SET reminders_off_told = 1 WHERE id = ? AND reminders_off_told = 0",
                          (user_id,)).rowcount == 1


def accounts_to_remind(data_dir: str) -> list[ReminderAccount]:
    """Every account with reminder emails on that can be written to: a real account with a verified
    email that no admin has disabled."""
    with _conn(data_dir) as db:
        rows = db.execute(
            "SELECT u.id, u.email, u.reminders_on_at, u.timezone FROM users u "
            "JOIN account_security s ON s.user_id = u.id AND s.email_verified = 1 "
            "WHERE u.reminders_on_at IS NOT NULL AND COALESCE(u.is_demo, 0) = 0 AND u.disabled_at IS NULL "
            "ORDER BY u.id").fetchall()
    return [ReminderAccount(id=row["id"], email=row["email"], on_since=datetime.fromisoformat(row["reminders_on_at"]),
                            timezone=row["timezone"]) for row in rows]


def set_beta(data_dir: str, user_id: str, beta: bool) -> bool:
    """Make an account a beta tester, or an ordinary account again. Its messages for today follow at
    once: a new tester is topped up to the tester's allowance, and one who stops being a tester keeps
    no more than the ordinary one. False if there is no such account, or it is a demo."""
    with _conn(data_dir) as db:
        changed = db.execute("UPDATE users SET is_beta = ?, updated_at = ? WHERE id = ? AND COALESCE(is_demo, 0) = 0",
                             (int(beta), _now(), user_id)).rowcount == 1
        if changed and beta:
            db.execute("UPDATE users SET credits_remaining = MAX(credits_remaining, ?) WHERE id = ?",
                       (beta_daily_credits(), user_id))
        elif changed:
            db.execute("UPDATE users SET credits_remaining = MIN(credits_remaining, ?) WHERE id = ?",
                       (user_daily_credits(), user_id))
    return changed


# ── Invitations ───────────────────────────────────────────────────────────────
# An admin invites one email address. The link makes an account with that address and no other,
# already verified and a beta tester, so the person invited sets a name and a password and is in.
# The address is the admin's word, not the visitor's: a link cannot be used to take an address its
# holder was not given.

INVITE_DAYS = 7


@dataclass(frozen=True)
class Invite:
    id: str
    email: str
    created_at: str
    expires_at: str
    created_by: str


def create_invite(data_dir: str, email: str, created_by: str) -> tuple[Invite, str]:
    """Invite this address, and return the invitation with the token for its link. The token is
    returned once and only its hash is kept. An earlier invitation to the same address is replaced,
    so its link stops working."""
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    invite = Invite(id=secrets.token_hex(6), email=email.lower().strip(), created_at=now.isoformat(),
                    expires_at=(now + timedelta(days=INVITE_DAYS)).isoformat(), created_by=created_by)
    with _conn(data_dir) as db:
        db.execute("DELETE FROM invites WHERE email = ? OR expires_at <= ?", (invite.email, now.isoformat()))
        db.execute("INSERT INTO invites VALUES (?, ?, ?, ?, ?, ?)",
                   (invite.id, invite.email, _hash_token(token), invite.created_at, invite.expires_at, invite.created_by))
    return invite, token


def pending_invites(data_dir: str) -> list[Invite]:
    """Invitations that can still be accepted, newest first. Expired ones are deleted on the way."""
    with _conn(data_dir) as db:
        db.execute("DELETE FROM invites WHERE expires_at <= ?", (_now(),))
        rows = db.execute("SELECT id, email, created_at, expires_at, created_by FROM invites "
                          "ORDER BY created_at DESC").fetchall()
    return [Invite(**dict(row)) for row in rows]


def revoke_invite(data_dir: str, invite_id: str) -> bool:
    """Withdraw an invitation, so its link stops working. False if there is none with this id."""
    with _conn(data_dir) as db:
        return db.execute("DELETE FROM invites WHERE id = ?", (invite_id,)).rowcount == 1


def invited_email(data_dir: str, token: str) -> Optional[str]:
    """The address this invitation link is for; None if the link is unknown, used, withdrawn or expired."""
    with _conn(data_dir) as db:
        row = db.execute("SELECT email FROM invites WHERE token_hash = ? AND expires_at > ?",
                         (_hash_token(token), _now())).fetchone()
    return row["email"] if row else None


def accept_invite(data_dir: str, token: str, display_name: str, password: str) -> Optional[User]:
    """Make the account an invitation is for: its email already verified, a beta tester, with the
    tester's messages for today. The invitation is used up in the same step. None if the link is no
    longer good or the address has an account by now."""
    from argon2 import PasswordHasher
    password_hash = PasswordHasher().hash(password)       # slow by design: before the database is locked
    uid, now, credits = _new_id(), _now(), beta_daily_credits()
    with _conn(data_dir) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT email FROM invites WHERE token_hash = ? AND expires_at > ?",
                         (_hash_token(token), now)).fetchone()
        if row is None:
            return None
        email = row["email"]
        db.execute("DELETE FROM invites WHERE email = ?", (email,))
        try:
            db.execute(
                "INSERT INTO users (id, email, password_hash, display_name, created_at, updated_at, "
                "credits_remaining, credits_reset_on, is_beta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
                (uid, email, password_hash, display_name, now, now, credits, _today()))
        except sqlite3.IntegrityError:
            return None         # the address signed up on its own in the meantime
        db.execute("INSERT INTO account_security(user_id, email_verified) VALUES (?, 1)", (uid,))
    return User(id=uid, email=email, display_name=display_name, credits_remaining=credits, is_beta=True)


def delete_user(data_dir: str, user_id: str) -> None:
    """Delete the account. Its sessions, account links, authenticator, recovery codes and
    chat threads go with it; what it stored outside users.db is the caller's to erase."""
    with _conn(data_dir) as db:
        db.execute("DELETE FROM users WHERE id = ?", (user_id,))


def users_with_email_domain(data_dir: str, domain: str) -> list[User]:
    """Every account whose email ends in @`domain`, oldest first."""
    with _conn(data_dir) as db:
        rows = db.execute(
            "SELECT id, email, display_name, COALESCE(is_demo, 0) as is_demo, "
            "COALESCE(credits_remaining, 0) as credits_remaining "
            "FROM users WHERE email LIKE ? ESCAPE '\\' ORDER BY created_at, email",
            ("%@" + domain.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"),),
        ).fetchall()
    return [
        User(id=r["id"], email=r["email"], display_name=r["display_name"],
             is_demo=bool(r["is_demo"]), credits_remaining=int(r["credits_remaining"]))
        for r in rows
    ]


def consume_user_credit(data_dir: str, user_id: str) -> int | None:
    """Consume one account credit. Return remaining credits, or None if exhausted."""
    with _conn(data_dir) as db:
        _refill_daily_credits(db, user_id)
        cursor = db.execute(
            "UPDATE users SET credits_remaining = credits_remaining - 1, updated_at = ? "
            "WHERE id = ? AND credits_remaining > 0",
            (_now(), user_id),
        )
        if cursor.rowcount == 0:
            return None
        row = db.execute(
            "SELECT credits_remaining FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        return None
    remaining = int(row["credits_remaining"])
    return remaining if remaining >= 0 else None


# ── Session CRUD ──────────────────────────────────────────────────────────────

SESSION_TTL_DAYS = 30


def create_session(data_dir: str, user_id: str, *, db: sqlite3.Connection | None = None) -> str:
    """Create an auth session. Returns the raw (unhashed) token."""
    if db is None:
        with _conn(data_dir) as owned_db:
            return create_session(data_dir, user_id, db=owned_db)
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token)
    sid = _new_id()
    now = _now()
    expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)).isoformat()
    db.execute(
        "INSERT INTO auth_sessions (id, user_id, token_hash, created_at, expires_at, last_seen_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (sid, user_id, token_hash, now, expires, now),
    )
    return raw_token


def get_session_user(data_dir: str, raw_token: str, zone: Optional[str] = None) -> Optional[User]:
    """Look up a session by raw token. Returns User if valid and not expired.

    `zone` is the IANA timezone the request came from, if it named one. It is kept on the account,
    so a time the user gave ("4pm") can be placed when they are not online. A demo has none kept.
    """
    token_hash = _hash_token(raw_token)
    now = _now()
    with _conn(data_dir) as db:
        row = db.execute(
            "SELECT s.id as sid, s.expires_at, u.id, u.email, u.display_name, "
            "       COALESCE(u.is_demo, 0) as is_demo, u.demo_expires_at, u.disabled_at, "
            "       COALESCE(u.is_beta, 0) as is_beta "
            "FROM auth_sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ?",
            (token_hash,),
        ).fetchone()
        if row is None or row["expires_at"] <= now or row["disabled_at"]:
            return None
        if not row["is_demo"]:
            verified = db.execute("SELECT email_verified FROM account_security WHERE user_id = ?", (row["id"],)).fetchone()
            if verified is None or not verified[0]:
                return None
        # Expire demo accounts at the user level too (belt-and-suspenders).
        if row["is_demo"] and row["demo_expires_at"] and row["demo_expires_at"] <= now:
            return None
        db.execute(
            "UPDATE auth_sessions SET last_seen_at = ? WHERE token_hash = ?",
            (now, token_hash),
        )
        if zone and not row["is_demo"]:
            db.execute("UPDATE users SET timezone = ? WHERE id = ? AND timezone IS NOT ?", (zone, row["id"], zone))
        # Read after the refill, so a client that stops sending at zero sees the new day's credits.
        _refill_daily_credits(db, row["id"])
        credits = db.execute(
            "SELECT credits_remaining FROM users WHERE id = ?", (row["id"],),
        ).fetchone()[0]
    return User(
        id=row["id"], email=row["email"], display_name=row["display_name"],
        is_demo=bool(row["is_demo"]), credits_remaining=int(credits), is_beta=bool(row["is_beta"]),
    )


def delete_session(data_dir: str, raw_token: str) -> None:
    token_hash = _hash_token(raw_token)
    with _conn(data_dir) as db:
        db.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))


# ── Chat thread CRUD ──────────────────────────────────────────────────────────

class ThreadOwnershipError(ValueError):
    """A client supplied an ID owned by another account."""


def ensure_thread(data_dir: str, user_id: str, thread_id: str, title: Optional[str] = None) -> ChatThread:
    """Create thread if it doesn't exist, or touch last_active_at."""
    now = _now()
    with _conn(data_dir) as db:
        db.execute(
            "INSERT INTO chat_threads (id, user_id, title, created_at, last_active_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
            (thread_id, user_id, title, now, now),
        )
        existing = db.execute(
            "SELECT id, user_id, title, created_at, last_active_at FROM chat_threads WHERE id = ? AND user_id = ?",
            (thread_id, user_id),
        ).fetchone()
        if existing is None:
            raise ThreadOwnershipError("Session not found")
        db.execute(
            "UPDATE chat_threads SET last_active_at = ? WHERE id = ? AND user_id = ?",
            (now, thread_id, user_id),
        )
        return ChatThread(
            id=existing["id"], user_id=existing["user_id"], title=existing["title"],
            created_at=existing["created_at"], last_active_at=now,
        )


def list_threads(data_dir: str, user_id: str) -> list[ChatThread]:
    with _conn(data_dir) as db:
        rows = db.execute(
            "SELECT id, user_id, title, created_at, last_active_at FROM chat_threads "
            "WHERE user_id = ? ORDER BY last_active_at DESC",
            (user_id,),
        ).fetchall()
    return [
        ChatThread(id=r["id"], user_id=r["user_id"], title=r["title"],
                   created_at=r["created_at"], last_active_at=r["last_active_at"])
        for r in rows
    ]


def delete_thread(data_dir: str, user_id: str, thread_id: str) -> bool:
    with _conn(data_dir) as db:
        cursor = db.execute(
            "DELETE FROM chat_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
        )
    return cursor.rowcount > 0


# ── Demo user helpers ─────────────────────────────────────────────────────────

DEMO_TTL_HOURS = 24


def create_demo_user(data_dir: str) -> tuple[User, str]:
    """Create an ephemeral demo user. Returns (User, raw_session_token)."""
    uid = _new_id()
    email = f"demo_{uid}@local"
    now = _now()
    expires = (datetime.now(timezone.utc) + timedelta(hours=DEMO_TTL_HOURS)).isoformat()
    with _conn(data_dir) as db:
        db.execute(
            "INSERT INTO users "
            "(id, email, password_hash, display_name, created_at, updated_at, "
            "is_demo, demo_expires_at, credits_remaining) "
            "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (uid, email, "", "Demo User", now, now, expires, DEMO_INITIAL_CREDITS),
        )
    user = User(
        id=uid,
        email=email,
        display_name="Demo User",
        is_demo=True,
        credits_remaining=DEMO_INITIAL_CREDITS,
    )
    token = create_session(data_dir, uid)
    return user, token


def delete_expired_demo_users(data_dir: str) -> list[str]:
    """Delete expired demo users from the DB; return their user_ids for filesystem cleanup."""
    now = _now()
    with _conn(data_dir) as db:
        rows = db.execute(
            "SELECT id FROM users WHERE is_demo = 1 AND demo_expires_at IS NOT NULL AND demo_expires_at < ?",
            (now,),
        ).fetchall()
        expired_ids = [r["id"] for r in rows]
        if expired_ids:
            db.executemany("DELETE FROM users WHERE id = ?", [(uid,) for uid in expired_ids])
    return expired_ids
