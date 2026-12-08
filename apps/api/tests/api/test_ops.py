"""The ops store, what writes to it, and the admin's route that reads it."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
import time_machine

import kairo.agents.graph as graph_module
import kairo.api.app as app_module
import kairo.api.auth as auth_module
import kairo.storage.user_store as user_store
from kairo.api.auth import is_admin
from kairo.core.observability.model_calls import ModelCallRecorder
from kairo.storage import ops_store
from kairo.storage.user_store import User

NOON = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    ops_store.start(str(tmp_path))
    yield str(tmp_path)
    ops_store.stop()


def today(data_dir: str) -> ops_store.DayStats:
    return ops_store.daily_stats(data_dir, days=1)[0]


# ── The store ─────────────────────────────────────────────────────────────────


def test_a_day_counts_turns_latency_and_what_went_wrong(store):
    with time_machine.travel(NOON, tick=False):
        for ms in (1000, 2000, 3000, 4000, 20000):
            ops_store.record_request("/orchestrator/stream", 200, ms)
        ops_store.record_request("/orchestrator/stream", 402, 5)
        ops_store.record_request("/orchestrator/stream", 429, 5)
        ops_store.record_request("/personal-manager/tasks", 500, 40)
        ops_store.record_request("/personal-manager/tasks", 200, 40)      # answered, but not a chat turn
        ops_store.record_failed_turn("/orchestrator/stream")
        day = today(store)

    assert (day.day, day.turns, day.p50_seconds, day.p90_seconds) == ("2026-11-12", 5, 3.0, 20.0)
    assert (day.server_errors, day.failed_turns, day.no_credit, day.rate_limited) == (1, 1, 1, 1)


def test_days_are_utc_days_and_an_empty_day_is_zeros(store):
    with time_machine.travel(NOON - timedelta(days=1), tick=False):
        ops_store.record_request("/orchestrator/stream", 200, 1500)
    with time_machine.travel(NOON, tick=False):
        yesterday, this_day = ops_store.daily_stats(store, days=2)

    assert (yesterday.day, yesterday.turns) == ("2026-11-11", 1)
    assert (this_day.turns, this_day.p90_seconds, this_day.model_calls, this_day.cost_usd) == (0, None, 0, None)


def test_model_cost_needs_a_price_for_every_model_used(store, monkeypatch):
    with time_machine.travel(NOON, tick=False):
        ops_store.record_model_call("gpt-4o-mini", ok=True, ms=800, input_tokens=1_000_000, output_tokens=500_000)
        ops_store.record_model_call("gpt-4o-mini", ok=False, ms=30)
        monkeypatch.delenv("MODEL_PRICES", raising=False)
        unpriced = today(store)
        monkeypatch.setenv("MODEL_PRICES", '{"gpt-4o-mini": [0.15, 0.6]}')
        priced = today(store)
        ops_store.record_model_call("other-model", ok=True, ms=10, input_tokens=5)
        partly = today(store)

    assert (unpriced.model_calls, unpriced.model_failures, unpriced.input_tokens, unpriced.cost_usd) == (2, 1, 1_000_000, None)
    assert priced.cost_usd == 0.45
    assert partly.cost_usd is None          # a total that leaves a model out would read as the whole bill


def test_prices_that_are_not_json_give_no_cost(monkeypatch):
    assert ops_store.model_prices('{"m": [1, 2]}') == {"m": (1.0, 2.0)}
    assert ops_store.model_prices("gpt-4o-mini=0.15") == {} and ops_store.model_prices('{"m": 3}') == {}


def test_nothing_is_recorded_before_start_or_after_stop(tmp_path):
    ops_store.record_request("/orchestrator/stream", 200, 10)
    assert not (tmp_path / "ops.db").exists()
    ops_store.start(str(tmp_path))
    ops_store.stop()
    ops_store.record_request("/orchestrator/stream", 200, 10)
    assert today(str(tmp_path)).turns == 0


def test_old_rows_are_deleted(store):
    with time_machine.travel(NOON - timedelta(days=ops_store.RETENTION_DAYS + 2), tick=False):
        ops_store.record_request("/orchestrator/stream", 200, 10)
    with time_machine.travel(NOON, tick=False):
        ops_store.record_request("/orchestrator/stream", 200, 10)
    with sqlite3.connect(f"{store}/ops.db") as db:
        assert db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 1


def test_the_store_holds_no_one_and_no_text(store):
    ops_store.record_request("/personal-manager/sessions/{session_id}", 200, 10)
    with sqlite3.connect(f"{store}/ops.db") as db:
        columns = {row[1] for table in ("requests", "failed_turns", "model_calls")
                   for row in db.execute(f"PRAGMA table_info({table})")}
    assert columns == {"at", "route", "status", "ms", "model", "ok", "input_tokens", "output_tokens"}


# ── Alerts ────────────────────────────────────────────────────────────────────


def test_alerts_are_about_the_last_hour_only(store):
    with time_machine.travel(NOON - timedelta(hours=2), tick=False):
        for _ in range(5):
            ops_store.record_request("/personal-manager/tasks", 500, 10)
    with time_machine.travel(NOON, tick=False):
        assert ops_store.alerts(store) == []
        ops_store.record_request("/personal-manager/tasks", 500, 10)
        ops_store.record_request("/personal-manager/tasks", 500, 10)
        assert ops_store.alerts(store) == []                      # two are under the limit of three
        ops_store.record_failed_turn("/orchestrator/stream")
        assert ops_store.alerts(store) == ["3 failed requests or turns in the last hour"]


def test_alerts_for_failed_model_calls_and_slow_turns(store, monkeypatch):
    with time_machine.travel(NOON, tick=False):
        for _ in range(3):
            ops_store.record_model_call("gpt-4o-mini", ok=False, ms=10)
        for _ in range(4):
            ops_store.record_request("/orchestrator/stream", 200, 40_000)
        assert ops_store.alerts(store) == ["3 failed model calls in the last hour"]    # four turns are too few to judge
        ops_store.record_request("/orchestrator/stream", 200, 40_000)
        assert ops_store.alerts(store) == ["3 failed model calls in the last hour",
                                           "chat turns took 40.0 s at the 90th percentile in the last hour"]
        monkeypatch.setenv("OPS_ALERT_P90_SECONDS", "60")
        monkeypatch.setenv("OPS_ALERT_MODEL_FAILURES", "10")
        assert ops_store.alerts(store) == []


# ── What writes to it ─────────────────────────────────────────────────────────


def test_a_model_call_is_recorded_with_its_tokens_and_a_failure_without(store):
    recorder = ModelCallRecorder("gpt-4o-mini")
    done, failed = uuid4(), uuid4()
    reply = SimpleNamespace(generations=[[SimpleNamespace(message=SimpleNamespace(
        usage_metadata={"input_tokens": 120, "output_tokens": 30}))]], llm_output=None)
    with time_machine.travel(NOON, tick=True):
        recorder.on_chat_model_start({}, [], run_id=done)
        recorder.on_llm_end(reply, run_id=done)
        recorder.on_chat_model_start({}, [], run_id=failed)
        recorder.on_llm_error(RuntimeError("401"), run_id=failed)
        day = today(store)

    assert (day.model_calls, day.model_failures, day.input_tokens, day.output_tokens) == (2, 1, 120, 30)


@pytest.fixture
def chat(authed_client, monkeypatch):
    monkeypatch.setattr(app_module, "_rate_limit", lambda *_a, **_k: None)
    monkeypatch.setattr(app_module, "_consume_credit_or_402", lambda *_a, **_k: None)
    monkeypatch.setattr(user_store, "ensure_thread", lambda *_a, **_k: None)
    return authed_client


def recorded(data_dir) -> list[tuple[str, int]]:
    with sqlite3.connect(f"{data_dir}/ops.db") as db:
        return db.execute("SELECT route, status FROM requests ORDER BY rowid").fetchall()


def test_requests_are_recorded_by_route_pattern_and_health_checks_are_not(chat, monkeypatch, tmp_path):
    async def graph(message, _config):
        yield ("token", "ok")

    monkeypatch.setattr(graph_module, "astream_graph", graph)
    chat.post("/orchestrator/stream", json={"message": "add milk", "session_id": "s"})
    chat.get("/personal-manager/sessions/pm-private-thread-name")
    chat.get("/health")
    chat.get("/no-such-route")

    rows = recorded(tmp_path)
    assert rows[0] == ("/orchestrator/stream", 200)
    assert rows[1][0] == "/personal-manager/sessions/{session_id}"
    assert len(rows) == 2 and "pm-private-thread-name" not in repr(rows)


def test_a_turn_that_raises_is_recorded_as_failed(chat, monkeypatch, tmp_path):
    async def graph(message, _config):
        yield ("progress", "Thinking…")
        raise RuntimeError("the model is down")

    monkeypatch.setattr(graph_module, "astream_graph", graph)
    response = chat.post("/orchestrator/stream", json={"message": "add milk", "session_id": "s"})

    assert response.status_code == 200 and "internal error" in response.text
    assert today(str(tmp_path)).failed_turns == 1


def test_a_refused_request_is_recorded_with_its_status(authed_client, monkeypatch, tmp_path):
    from fastapi import HTTPException

    def refuse(*_a, **_k):
        raise HTTPException(status_code=402, detail="No credits left today.")

    monkeypatch.setattr(app_module, "_rate_limit", lambda *_a, **_k: None)
    monkeypatch.setattr(app_module, "_consume_credit_or_402", refuse)
    monkeypatch.setattr(user_store, "ensure_thread", lambda *_a, **_k: None)
    authed_client.post("/orchestrator/stream", json={"message": "add milk", "session_id": "s"})

    assert recorded(tmp_path) == [("/orchestrator/stream", 402)]
    assert today(str(tmp_path)).no_credit == 1


# ── Who may read it ───────────────────────────────────────────────────────────


def user(email: str, demo: bool = False) -> User:
    return User(id="u1", email=email, display_name="U", is_demo=demo)


def test_an_admin_is_a_listed_email_and_never_a_demo_account(monkeypatch):
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    assert not is_admin(user("me@example.com"))
    monkeypatch.setenv("ADMIN_EMAILS", " Me@Example.com , other@example.com")
    assert is_admin(user("me@example.com")) and is_admin(user("OTHER@example.com"))
    assert not is_admin(user("someone@example.com")) and not is_admin(user("me@example.com", demo=True))


def test_stats_are_for_admins_only(authed_client, monkeypatch):
    assert authed_client.get("/ops/stats").status_code == 401            # not signed in

    monkeypatch.setattr(auth_module, "require_user", lambda request: user("someone@example.com"))
    monkeypatch.setenv("ADMIN_EMAILS", "me@example.com")
    assert authed_client.get("/ops/stats").status_code == 403

    monkeypatch.setattr(auth_module, "require_user", lambda request: user("me@example.com"))
    response = authed_client.get("/ops/stats?days=3")
    assert response.status_code == 200
    body = response.json()
    assert [day["turns"] for day in body["days"]] == [0, 0, 0] and body["alerts"] == [] and body["prices_set"] is False
    assert authed_client.get("/ops/stats?days=400").status_code == 422


def test_the_alerts_route_answers_503_with_counts_only(authed_client):
    assert authed_client.get("/health/alerts").json() == {"status": "ok", "alerts": []}
    for _ in range(3):
        ops_store.record_failed_turn("/orchestrator/stream")
    response = authed_client.get("/health/alerts")
    assert response.status_code == 503
    assert response.json() == {"status": "alerting", "alerts": ["3 failed requests or turns in the last hour"]}
