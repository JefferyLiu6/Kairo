"""Web chat (`/orchestrator/stream`) runs on the agent graph and streams what it did."""
from __future__ import annotations

import pytest

import kairo.agents.graph as graph_module
import kairo.api.app as app_module
import kairo.storage.user_store as user_store


@pytest.fixture
def chat(authed_client, monkeypatch):
    async def graph(message, _config):
        yield ("token", f"graph: {message}")
        yield ("outcome", "acted")

    monkeypatch.setattr(graph_module, "astream_graph", graph)
    monkeypatch.setattr(app_module, "_rate_limit", lambda *_a, **_k: None)
    monkeypatch.setattr(app_module, "_consume_credit_or_402", lambda *_a, **_k: None)
    monkeypatch.setattr(user_store, "ensure_thread", lambda *_a, **_k: None)

    def send(message: str) -> str:
        response = authed_client.post("/orchestrator/stream", json={"message": message, "session_id": "setting"})
        assert response.status_code == 200
        return response.text

    return send


def test_web_chat_runs_on_the_agent_graph(chat, monkeypatch):
    monkeypatch.setenv("KAIRO_AGENT", "legacy")   # the old switch is gone and changes nothing
    assert "graph: add milk" in chat("add milk")


def test_the_stream_says_whether_the_turn_carried_anything_out(chat):
    assert 'data: {"outcome": "acted"}' in chat("add milk")


def test_pressing_approve_or_reject_costs_no_message_and_works_with_none_left(authed_client, monkeypatch):
    """An approval card's buttons send "approve <id>" or "reject <id>". That answers Kairo's own
    question, so it is not charged, and it is not refused for want of credits."""
    from fastapi import HTTPException

    async def graph(message, _config):
        yield ("token", f"graph: {message}")

    charged = []

    def out_of_credits(user):
        charged.append(user)
        raise HTTPException(status_code=402, detail="No credits left today.")

    monkeypatch.setattr(graph_module, "astream_graph", graph)
    monkeypatch.setattr(app_module, "_rate_limit", lambda *_a, **_k: None)
    monkeypatch.setattr(app_module, "_consume_credit_or_402", out_of_credits)
    monkeypatch.setattr(user_store, "ensure_thread", lambda *_a, **_k: None)

    def send(message: str, key: str = ""):
        return authed_client.post("/orchestrator/stream", json={"message": message, "session_id": "s"},
                                  headers={"Idempotency-Key": key} if key else {})

    for command in ("approve 1a2b3c4d", "Reject 1a2b3c4d", "approve", " reject "):
        assert send(command).status_code == 200 and f"graph: {command}" in send(command).text
    assert send("approve 1a2b3c4d", key="0123456789abcdef0123456789abcdef").status_code == 200    # the web app's path
    assert charged == []

    # Anything else is a request, and is charged: a yes in words is read by a model.
    for message in ("yes please", "approve it and also add milk", "approve 1a2b3c4d and delete everything"):
        assert send(message).status_code == 402
    assert len(charged) == 3
