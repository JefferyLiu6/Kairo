"""
What the service did, for the person running it: requests, chat turns that failed, and model calls.

One SQLite file for the whole service (`ops.db` in the data directory), not one per
user, and nothing in it says who: a row is a time, a route or a model name, a status,
a duration and token counts. No message, reply, user id or address is stored, so the
file can be read to answer "how many turns yesterday, how slow, how many failed, what
did the model cost" without opening anyone's data. Rows older than `RETENTION_DAYS`
are deleted.

Recording is on only between `start` and `stop`, which the API calls when it comes up
and goes down. A failure to record is logged and never reaches the request it describes.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)

RETENTION_DAYS = 30
ALERT_WINDOW = timedelta(hours=1)
CHAT_ROUTES = ("/orchestrator/stream", "/personal-manager/stream", "/personal-manager/chat")
_MIN_TURNS_FOR_LATENCY = 5     # a p90 over fewer turns than this is one slow request, not a trend

_SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    at     TEXT NOT NULL,       -- UTC, ISO 8601
    route  TEXT NOT NULL,       -- the route's pattern, never the address asked for
    status INTEGER NOT NULL,
    ms     REAL NOT NULL        -- until the last byte of the reply, so a streamed turn counts in full
);
CREATE INDEX IF NOT EXISTS idx_requests_at ON requests(at);
CREATE TABLE IF NOT EXISTS failed_turns (
    at    TEXT NOT NULL,
    route TEXT NOT NULL         -- a chat turn that raised; its request still answered 200
);
CREATE INDEX IF NOT EXISTS idx_failed_turns_at ON failed_turns(at);
CREATE TABLE IF NOT EXISTS model_calls (
    at            TEXT NOT NULL,
    model         TEXT NOT NULL,
    ok            INTEGER NOT NULL,
    ms            REAL NOT NULL,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_model_calls_at ON model_calls(at);
"""

_lock = threading.Lock()
_path: Optional[str] = None
_pruned_on: Optional[str] = None


@dataclass(frozen=True)
class DayStats:
    """One UTC day of the service."""
    day: str                      # YYYY-MM-DD
    turns: int                    # chat requests that were answered
    p50_seconds: Optional[float]  # of those turns; None on a day without any
    p90_seconds: Optional[float]
    server_errors: int            # replies with a 5xx status
    failed_turns: int             # chat turns that raised after their reply had started
    no_credit: int                # 402
    rate_limited: int             # 429
    model_calls: int
    model_failures: int
    input_tokens: int
    output_tokens: int
    cost_usd: Optional[float]     # None when a model used that day has no price set


def start(data_dir: str) -> None:
    """Begin recording into `ops.db` under `data_dir`."""
    global _path, _pruned_on
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, "ops.db")
    with closing(sqlite3.connect(path)) as db:
        db.executescript(_SCHEMA)
    with _lock:
        _path, _pruned_on = path, None


def stop() -> None:
    global _path
    with _lock:
        _path = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _write(sql: str, values: tuple) -> None:
    global _pruned_on
    with _lock:
        path = _path
        if path is None:
            return
        try:
            with closing(sqlite3.connect(path, timeout=2)) as db, db:
                db.execute(sql, values)
                today = _now().date().isoformat()
                if _pruned_on != today:
                    cutoff = (_now() - timedelta(days=RETENTION_DAYS)).isoformat()
                    for table in ("requests", "failed_turns", "model_calls"):
                        db.execute(f"DELETE FROM {table} WHERE at < ?", (cutoff,))
                    _pruned_on = today
        except sqlite3.Error:
            logger.warning("could not record to the ops store", exc_info=True)


def record_request(route: str, status: int, ms: float) -> None:
    _write("INSERT INTO requests (at, route, status, ms) VALUES (?, ?, ?, ?)",
           (_now().isoformat(), route, status, round(ms, 1)))


def record_failed_turn(route: str) -> None:
    _write("INSERT INTO failed_turns (at, route) VALUES (?, ?)", (_now().isoformat(), route))


def record_model_call(model: str, *, ok: bool, ms: float, input_tokens: int = 0, output_tokens: int = 0) -> None:
    _write("INSERT INTO model_calls (at, model, ok, ms, input_tokens, output_tokens) VALUES (?, ?, ?, ?, ?, ?)",
           (_now().isoformat(), model, int(ok), round(ms, 1), input_tokens, output_tokens))


def model_prices(raw: Optional[str] = None) -> dict[str, tuple[float, float]]:
    """US dollars per million input and output tokens for each model, from MODEL_PRICES:
    `{"gpt-4o-mini": [0.15, 0.6]}`. Prices change and are not built in; a model without one has no cost."""
    raw = os.environ.get("MODEL_PRICES", "") if raw is None else raw
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
        return {str(model): (float(price[0]), float(price[1])) for model, price in parsed.items()}
    except (ValueError, TypeError, IndexError, AttributeError, KeyError):
        logger.warning("MODEL_PRICES is not JSON of the form {\"model\": [input, output]}; no cost is shown")
        return {}


def _percentile(values: list[float], share: float) -> Optional[float]:
    """Nearest-rank percentile, in seconds, of durations given in milliseconds."""
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(share * len(ordered)) - 1)] / 1000, 2)


def _rows(db: sqlite3.Connection, sql: str, since: str) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    return db.execute(sql, (since,)).fetchall()


def daily_stats(data_dir: str, days: int = 7) -> list[DayStats]:
    """The last `days` UTC days, today last. A day with nothing recorded is all zeros."""
    path = os.path.join(data_dir, "ops.db")
    today = _now().date()
    wanted = [(today - timedelta(days=back)).isoformat() for back in range(days - 1, -1, -1)]
    if not os.path.exists(path):
        requests, failed, calls = [], [], []
    else:
        with closing(sqlite3.connect(path, timeout=2)) as db:
            requests = _rows(db, "SELECT at, route, status, ms FROM requests WHERE at >= ?", wanted[0])
            failed = _rows(db, "SELECT at FROM failed_turns WHERE at >= ?", wanted[0])
            calls = _rows(db, "SELECT at, model, ok, input_tokens, output_tokens FROM model_calls WHERE at >= ?", wanted[0])
    prices = model_prices()
    stats = []
    for day in wanted:
        asked = [row for row in requests if row["at"].startswith(day)]
        turn_ms = [row["ms"] for row in asked if row["route"] in CHAT_ROUTES and row["status"] == 200]
        made = [row for row in calls if row["at"].startswith(day)]
        priced = all(row["model"] in prices for row in made)
        cost = sum(row["input_tokens"] * prices[row["model"]][0] + row["output_tokens"] * prices[row["model"]][1]
                   for row in made) / 1_000_000 if made and priced else None
        stats.append(DayStats(
            day=day, turns=len(turn_ms), p50_seconds=_percentile(turn_ms, 0.5), p90_seconds=_percentile(turn_ms, 0.9),
            server_errors=sum(1 for row in asked if row["status"] >= 500),
            failed_turns=sum(1 for row in failed if row["at"].startswith(day)),
            no_credit=sum(1 for row in asked if row["status"] == 402),
            rate_limited=sum(1 for row in asked if row["status"] == 429),
            model_calls=len(made), model_failures=sum(1 for row in made if not row["ok"]),
            input_tokens=sum(row["input_tokens"] for row in made),
            output_tokens=sum(row["output_tokens"] for row in made),
            cost_usd=None if cost is None else round(cost, 4)))
    return stats


def _limit(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name, default)))
    except ValueError:
        return default


def alerts(data_dir: str) -> list[str]:
    """What has gone wrong in the last hour, in words that carry only counts; empty when nothing has.

    The limits are OPS_ALERT_ERRORS (failed requests and turns, default 3), OPS_ALERT_MODEL_FAILURES
    (default 3) and OPS_ALERT_P90_SECONDS (default 30, over at least five turns).
    """
    path = os.path.join(data_dir, "ops.db")
    if not os.path.exists(path):
        return []
    since = (_now() - ALERT_WINDOW).isoformat()
    with closing(sqlite3.connect(path, timeout=2)) as db:
        requests = _rows(db, "SELECT route, status, ms FROM requests WHERE at >= ?", since)
        failed = _rows(db, "SELECT at FROM failed_turns WHERE at >= ?", since)
        calls = _rows(db, "SELECT ok FROM model_calls WHERE at >= ?", since)
    found = []
    errors = sum(1 for row in requests if row["status"] >= 500) + len(failed)
    if errors and errors >= _limit("OPS_ALERT_ERRORS", 3):
        found.append(f"{errors} failed requests or turns in the last hour")
    model_failures = sum(1 for row in calls if not row["ok"])
    if model_failures and model_failures >= _limit("OPS_ALERT_MODEL_FAILURES", 3):
        found.append(f"{model_failures} failed model calls in the last hour")
    turn_ms = [row["ms"] for row in requests if row["route"] in CHAT_ROUTES and row["status"] == 200]
    p90 = _percentile(turn_ms, 0.9)
    if p90 is not None and len(turn_ms) >= _MIN_TURNS_FOR_LATENCY and p90 > _limit("OPS_ALERT_P90_SECONDS", 30):
        found.append(f"chat turns took {p90} s at the 90th percentile in the last hour")
    return found


def as_json(stats: list[DayStats]) -> list[dict]:
    return [asdict(day) for day in stats]
