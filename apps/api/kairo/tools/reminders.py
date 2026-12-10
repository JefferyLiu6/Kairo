"""
Reminder emails, as far as a reply and the task list are concerned: which tasks get one, when a
task is due as a moment in time, and what a reply may say about it.

A task gets a reminder email only if it has a due time ("2026-11-12T16:00:00"); a task due on a
day with no time gets none. The email is sent by a loop in the API process (kairo/api/reminders.py),
and only to an account that has turned reminder emails on. So a reply that stores such a task says
which it is: an email will come, or reminder emails are off and none will. That none will come is
said once to an account, the first time it stores such a task, and again only if it has had
reminder emails on in between.
"""
from __future__ import annotations

from datetime import datetime, tzinfo
from typing import Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from kairo.core.domain.receipt import Receipt
from kairo.storage import admin_store
from kairo.storage.user_store import reminder_settings, tell_reminders_off_once
from kairo.utils.clock import calendar_zone

WILL_BE_SENT = "You'll get a reminder email when it is due."
WILL_BE_SENT_EACH = "You'll get a reminder email for each when it is due."
PAUSED = ("Reminder emails are paused right now, so an email may not be sent when it is due. "
          "It stays on your list with its due time.")
OFF = ("Reminder emails are off for your account, so no email will be sent when it is due. "
       "You can turn them on under Account security.")
NOT_IN_DEMO = "Reminder emails are not sent in the demo, so no email will be sent when it is due."


def account_zone(name: Optional[str]) -> ZoneInfo:
    """The zone an account's times are read in: the one its browser last reported, else the server's."""
    try:
        return ZoneInfo(name) if name else calendar_zone()
    except (ZoneInfoNotFoundError, ValueError):
        return calendar_zone()


def due_moment(due: Optional[str], zone: tzinfo) -> Optional[datetime]:
    """When a task with this stored due value is due, as a moment in `zone`. None for a task with no
    due time: one with no due date at all, or one due on a day with no time."""
    if not due or len(due) <= 10:
        return None
    try:
        return datetime.fromisoformat(due).replace(tzinfo=zone)
    except ValueError:
        return None


def _newly_timed(receipts: Sequence[Receipt], now: datetime) -> int:
    """How many open tasks these receipts left with a due time that is new and still ahead. `now`
    carries the zone the user is in, which is the zone the due time was given in."""
    count = 0
    zone = now.tzinfo or calendar_zone()
    for receipt in receipts:
        for change in receipt.changes:
            after = change.after or {}
            if change.store != "todos" or change.kind == "removed" or after.get("done"):
                continue
            if change.kind == "changed" and (change.before or {}).get("due") == after.get("due"):
                continue                                    # checked off or reworded: its due time is not news
            moment = due_moment(after.get("due"), zone)
            if moment is not None and moment > now:
                count += 1
    return count


def reply_note(receipts: Sequence[Receipt], user_id: str, data_dir: str, now: datetime) -> str:
    """What a reply adds when the turn stored a task with a due time: whether a reminder email will
    be sent for it. Empty when no such task was stored, or when the tasks belong to no account
    (a script, an eval), where there is nobody to email and nothing to turn on."""
    count = _newly_timed(receipts, now)
    if not count:
        return ""
    settings = reminder_settings(data_dir, user_id)
    if settings is None:
        return ""
    if settings.is_demo or not settings.on:
        # No email will come. That is said once, the first time it matters, and not in every reply.
        if not tell_reminders_off_once(data_dir, user_id):
            return ""
        return NOT_IN_DEMO if settings.is_demo else OFF
    if admin_store.is_off(data_dir, "reminders"):
        return PAUSED
    return WILL_BE_SENT if count == 1 else WILL_BE_SENT_EACH
