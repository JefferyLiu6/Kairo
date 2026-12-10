"""
Reminder emails: when a task with a due time comes due, email its owner.

Only for an account that has turned reminder emails on (they are off until it does), and only
for a task with a due time. A task due on a day with no time gets none, and neither does a
calendar event.

A loop in this process makes a pass every `REMINDER_CHECK_SECONDS`. A pass does two things, and
both leave a record in reminders.db (kairo/storage/reminder_store.py), so a restart continues
from the record instead of from memory:

1. It notices, for each account, the tasks that came due since that account was last looked at.
2. It settles every reminder that is waiting. One that is at most an hour old is sent, and the
   email says so if it is more than a few minutes late. An older one is not sent. One whose task
   was finished, removed or moved in the meantime is dropped, and so is one for an account that
   has turned reminders off since. An account is sent at most `REMINDER_DAILY_LIMIT` in 24 hours,
   and the whole service `REMINDER_DAILY_LIMIT_TOTAL`, which leaves the rest of the mail
   provider's daily allowance for sign-in mail.

The email is recorded as sent after the mail provider takes it. A send the provider does not take
stays waiting and is tried on the next pass. If the process dies between the two, that one email
is sent twice; the other order would lose it.

An admin can stop all of it with the `reminders` switch. While it is off no pass runs, as if the
process were down, and what came due in the meantime is handled the same way afterwards.

Never log a recipient, a task's title or a message body.
"""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from kairo.api import account_mail as mail
from kairo.api.auth import require_user
from kairo.api.rate_limit import RateLimitRule, enforce_rate_limit, env_limit, request_ip_bucket, user_bucket
from kairo.storage import admin_store, reminder_store
from kairo.storage.identity import IdentityUnavailable
from kairo.storage.reminder_store import DueTask, Outcome, Reminder
from kairo.storage.store import TodoItem, load_todos
from kairo.storage.user_store import ReminderAccount, User, accounts_to_remind, reminder_settings, set_reminders
from kairo.tools.receipts import due_phrase
from kairo.tools.reminders import account_zone, due_moment

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/reminders", tags=["reminders"])

LATE_AFTER = timedelta(minutes=5)       # a reminder sent later than this says that it is late
TOO_LATE_AFTER = timedelta(hours=1)     # one older than this is not sent at all
DAY = timedelta(hours=24)

OFF_PATH = "/auth/reminders/off"        # answered without a session: the link in an email


def _data_dir() -> str:
    return os.environ.get("DATA_DIR", "./data")


def check_seconds() -> int:
    """How often a pass is made (REMINDER_CHECK_SECONDS). 0 means the loop does not run."""
    return max(0, env_limit("REMINDER_CHECK_SECONDS", 60))


def daily_limit() -> int:
    """Reminder emails one account is sent in 24 hours (REMINDER_DAILY_LIMIT)."""
    return max(0, env_limit("REMINDER_DAILY_LIMIT", 20))


def daily_limit_total() -> int:
    """Reminder emails the whole service sends in 24 hours (REMINDER_DAILY_LIMIT_TOTAL)."""
    return max(0, env_limit("REMINDER_DAILY_LIMIT_TOTAL", 200))


# ── One pass ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class PassResult:
    """What one pass did with the reminders that were waiting."""
    sent: int = 0
    late: int = 0           # of those sent, how many said they were late
    missed: int = 0
    capped: int = 0
    dropped: int = 0
    refused: int = 0        # the mail provider did not take it; still waiting


def send_due_reminders(data_dir: str) -> Optional[PassResult]:
    """Make one pass: notice what came due, then settle what is waiting. None while an admin has
    reminders switched off."""
    if admin_store.is_off(data_dir, "reminders"):
        return None
    now = datetime.now(timezone.utc)
    accounts = {account.id: account for account in accounts_to_remind(data_dir)}
    for account in accounts.values():
        notice_due(data_dir, account, now)
    return settle_waiting(data_dir, accounts, now)


def notice_due(data_dir: str, account: ReminderAccount, now: datetime) -> None:
    """Write down this account's tasks that came due since it was last looked at. A task that was
    already due when reminders were turned on, or when it was added, did not come due since."""
    looked_at = reminder_store.checked_until(data_dir, account.id)
    since = max(looked_at, account.on_since) if looked_at else account.on_since
    try:
        tasks = load_todos(account.id, data_dir).items
    except ValueError:
        # The list could not be read. The account is not marked as looked at, so the next pass tries again.
        _log.error("Reminder pass could not read a task list")
        return
    zone = account_zone(account.timezone)
    due: list[DueTask] = []
    for task in tasks:
        moment = None if task.done else due_moment(task.due, zone)
        if moment is not None and task.due and since < moment <= now:
            due.append(DueTask(task_id=task.id, due=task.due, due_at=moment))
    reminder_store.notice(data_dir, account.id, due, now)


def settle_waiting(data_dir: str, accounts: dict[str, ReminderAccount], now: datetime) -> PassResult:
    """Send, or give up on, every reminder that is waiting. `accounts` are the ones that take reminders now."""
    counts = {"sent": 0, "late": 0, "missed": 0, "capped": 0, "dropped": 0, "refused": 0}
    for reminder in reminder_store.waiting(data_dir):
        account = accounts.get(reminder.user_id)
        if account is None:                       # reminders turned off, or the account disabled or deleted
            reminder_store.settle(data_dir, reminder, "dropped", now)
            counts["dropped"] += 1
            continue
        try:
            task = _open_task(data_dir, reminder)
        except ValueError:
            continue                              # the list cannot be read right now; it stays waiting
        late_by = now - reminder.due_at
        outcome: Outcome
        if task is None:
            outcome = "dropped"
        elif late_by > TOO_LATE_AFTER:
            outcome = "missed"
        elif reminder_store.sent_since(data_dir, now - DAY, account.id) >= daily_limit():
            outcome = "capped"
        elif reminder_store.sent_since(data_dir, now - DAY) >= daily_limit_total():
            _log.warning("Reminder emails reached the service's daily limit")
            outcome = "capped"
        else:
            try:
                _send_reminder(data_dir, account, task, late=late_by > LATE_AFTER, now=now)
            except Exception as exc:
                # The provider is not taking mail. The rest would fail the same way: try again next pass.
                _log.error("Reminder email delivery failed (%s); it will be tried again", type(exc).__name__)
                reminder_store.count_refusal(data_dir, reminder)
                counts["refused"] += 1
                break
            outcome = "sent"
            counts["late"] += late_by > LATE_AFTER
        reminder_store.settle(data_dir, reminder, outcome, now)
        counts[outcome] += 1
    return PassResult(**counts)


def _open_task(data_dir: str, reminder: Reminder) -> Optional[TodoItem]:
    """The task this reminder is for, if it is still open and still due when it was."""
    for task in load_todos(reminder.user_id, data_dir).items:
        if task.id == reminder.task_id:
            return task if not task.done and task.due == reminder.due else None
    return None


# ── The emails ────────────────────────────────────────────────────────────────

def _off_link(data_dir: str, origin: str, user_id: str, now: datetime) -> str:
    # In the fragment, so the token reaches no server log on the way to the page.
    return f"{origin}/reminders/off#token={reminder_store.new_off_link(data_dir, user_id, now)}"


def _one_line(text: str, limit: int = 150) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def reminder_message(title: str, due: str, zone: str, *, late: bool, origin: str, off_link: str) -> tuple[str, str]:
    """The subject and body of a reminder email."""
    due_line = due_phrase({"due": due})                 # "due Thu 12 Nov, 4 PM"
    lines = [_one_line(title, 500), f"{due_line[0].upper()}{due_line[1:]} ({zone} time)."]
    if late:
        lines += ["", "This reminder is late: Kairo could not send it at the time it was due."]
    lines += ["", "Your tasks:", f"{origin}/app", "",
              "You are getting this because reminder emails are on for your Kairo account. "
              "To turn them off without signing in, open:", off_link]
    return f"Reminder: {_one_line(title)}", "\n".join(lines)


def _send_reminder(data_dir: str, account: ReminderAccount, task: TodoItem, *, late: bool, now: datetime) -> None:
    origin = mail.configuration()["origin"]
    subject, body = reminder_message(task.title, task.due or "", account_zone(account.timezone).key, late=late,
                                     origin=origin, off_link=_off_link(data_dir, origin, account.id, now))
    mail.send_message(account.email, subject, body)


def _send_turned_on(data_dir: str, user: User, zone: str, now: datetime) -> None:
    """Tell the account that reminder emails are on. It is also the proof that mail reaches it."""
    origin = mail.configuration()["origin"]
    mail.send_message(user.email, "Kairo reminder emails are on", "\n".join([
        "Reminder emails are on for your Kairo account.", "",
        "When a task with a due time comes due, Kairo emails you its title at that time. A task due on a day "
        "with no time is not emailed, and neither is a calendar event. "
        f"You are sent at most {daily_limit()} reminders in 24 hours.", "",
        f"Times are read in the time zone your browser last reported: {zone}.", "",
        "To turn reminder emails off without signing in, open:", _off_link(data_dir, origin, user.id, now),
        "You can also turn them off under Account security.",
    ]))


# ── The loop ──────────────────────────────────────────────────────────────────

_stop = threading.Event()
_thread: Optional[threading.Thread] = None


def _loop(data_dir: str, interval: int) -> None:
    while not _stop.is_set():
        try:
            send_due_reminders(data_dir)
        except Exception as exc:
            # One bad pass must not end the loop. The error may quote stored data, so only its kind is logged.
            _log.error("Reminder pass failed (%s)", type(exc).__name__)
        _stop.wait(interval)


def start(data_dir: str) -> Optional[threading.Thread]:
    """Start the loop in this process and return its thread; None if REMINDER_CHECK_SECONDS is 0."""
    global _thread
    interval = check_seconds()
    if interval <= 0:
        return None
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(data_dir, interval), daemon=True)
    _thread.start()
    return _thread


def stop() -> None:
    _stop.set()


# ── The account's setting ─────────────────────────────────────────────────────

UNAVAILABLE = "Reminder emails are not available on this server."
NOT_SENT = "The confirmation email could not be sent, so reminder emails were not turned on. Please try again later."
BAD_LINK = "This link is no longer valid. Sign in and turn reminder emails off under Account security."


class ReminderSwitchRequest(BaseModel):
    on: bool


class OffLinkRequest(BaseModel):
    token: str = Field(min_length=20, max_length=128)


def _mail_configured() -> bool:
    try:
        mail.configuration()
    except IdentityUnavailable:
        return False
    return True


def _status(user: User) -> dict:
    settings = reminder_settings(_data_dir(), user.id)
    return {
        "on": bool(settings and settings.on),
        "email": user.email,
        "timezone": account_zone(settings.timezone if settings else None).key,
        "daily_limit": daily_limit(),
        "available": _mail_configured(),
        "paused": admin_store.is_off(_data_dir(), "reminders"),
    }


def _account_holder(request: Request) -> User:
    user = require_user(request)
    if user.is_demo:
        raise HTTPException(status_code=403, detail="Reminder emails are not sent in the demo.")
    return user


@router.get("")
def reminder_status(request: Request) -> dict:
    """Whether reminder emails are on for the account, and what they would be sent by."""
    return _status(_account_holder(request))


@router.post("")
def set_reminder_emails(body: ReminderSwitchRequest, request: Request) -> dict:
    """Turn reminder emails on or off. Turning them on sends one email saying so first, and they
    stay off if the mail provider does not take it."""
    user = _account_holder(request)
    data_dir = _data_dir()
    settings = reminder_settings(data_dir, user.id)
    already_on = bool(settings and settings.on)
    if body.on and not already_on:
        if not _mail_configured():
            raise HTTPException(status_code=503, detail=UNAVAILABLE)
        enforce_rate_limit(data_dir, [user_bucket(user.id, "reminders_on")],
                           [RateLimitRule(5, 3600, "reminders/on/hour")])
        try:
            _send_turned_on(data_dir, user, account_zone(settings.timezone if settings else None).key,
                            datetime.now(timezone.utc))
        except Exception as exc:
            _log.error("Reminder confirmation email delivery failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail=NOT_SENT) from None
    if body.on != already_on:
        set_reminders(data_dir, user.id, body.on)
    return _status(user)


@router.post("/off")
def turn_off_from_email(body: OffLinkRequest, request: Request) -> dict:
    """Turn reminder emails off with the link from one of them. No session is needed: the link was
    sent to the account's own address, and this is all it can do."""
    data_dir = _data_dir()
    enforce_rate_limit(data_dir, [request_ip_bucket(request, "reminders_off_ip")],
                       [RateLimitRule(10, 900, "reminders/off/15m")])
    user_id = reminder_store.off_link_account(data_dir, body.token, datetime.now(timezone.utc))
    if user_id is None or not set_reminders(data_dir, user_id, False):
        raise HTTPException(status_code=400, detail=BAD_LINK)
    return {"detail": "Reminder emails are off for this account. Your tasks keep their due times. "
                      "You can turn them on again under Account security."}
