"""How many web searches an account has run today.

A search costs money at the provider, so each account gets a few a day
(`SEARCH_DAILY_LIMIT`). The count is one small file in the account's own folder:
the UTC day and a number. What was searched for is not kept. The file is in the
account's export (`files/search_usage.json`) and goes with the folder when the
account is deleted.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone

from kairo.storage.store import pm_dir

DEFAULT_SEARCH_DAILY_LIMIT = 3
_FILE = "search_usage.json"
_lock = threading.Lock()       # one server process: a count is read and written back under it


def search_daily_limit() -> int:
    """Web searches one account may run each UTC day (SEARCH_DAILY_LIMIT). 0 turns search off."""
    raw = os.environ.get("SEARCH_DAILY_LIMIT", "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_SEARCH_DAILY_LIMIT
    except ValueError:
        return DEFAULT_SEARCH_DAILY_LIMIT


def _day(now: datetime) -> str:
    return now.astimezone(timezone.utc).date().isoformat()


def searches_return_at(now: datetime) -> datetime:
    """When the next UTC day starts, in the zone `now` is in."""
    utc = now.astimezone(timezone.utc)
    midnight = (utc + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(now.tzinfo)


def _path(user_id: str, data_dir: str) -> str:
    return os.path.join(pm_dir(user_id, data_dir), _FILE)


def _used(user_id: str, data_dir: str, day: str) -> int:
    try:
        with open(_path(user_id, data_dir), encoding="utf-8") as handle:
            record = json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError):
        return 0
    used = record.get("used") if isinstance(record, dict) and record.get("day") == day else 0
    return used if isinstance(used, int) and used > 0 else 0


def searches_left(user_id: str, data_dir: str, now: datetime) -> int:
    with _lock:
        return max(0, search_daily_limit() - _used(user_id, data_dir, _day(now)))


def take_search(user_id: str, data_dir: str, now: datetime) -> bool:
    """Count one search for today if the account has one left. False if it has none."""
    day = _day(now)
    with _lock:
        used = _used(user_id, data_dir, day)
        if used >= search_daily_limit():
            return False
        path = _path(user_id, data_dir)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temporary = f"{path}.tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump({"day": day, "used": used + 1}, handle)
        os.replace(temporary, path)
        return True
