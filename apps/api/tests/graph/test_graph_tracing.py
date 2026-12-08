"""What a turn sends to LangSmith when tracing is on: the conversation, never a credential."""
from __future__ import annotations

from dataclasses import replace

from langsmith import Client, tracing_context

from kairo.agents.graph import run_graph
from tests.graph.conftest import THREAD, USER, call, item


def test_a_traced_turn_is_named_and_tagged_and_carries_no_key(chat, monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(Client, "create_run", lambda _self, *args, **kwargs: sent.append({"args": args, **kwargs}))
    monkeypatch.setattr(Client, "update_run", lambda _self, *args, **kwargs: sent.append({"args": args, **kwargs}))
    client = Client(api_key="test-key-not-real", api_url="http://127.0.0.1:9", auto_batch_tracing=False)
    config = replace(chat.config, api_key="sk-model-secret", pm_api_key="sk-small-secret")
    chat.model += [call("add_todos", items=[item("buy milk")])]

    with tracing_context(enabled=True, client=client):
        reply = run_graph("add todo buy milk", config)

    assert "buy milk" in reply
    turn = next(run for run in sent if run.get("name") == "turn")
    metadata = turn["extra"]["metadata"]
    assert len(metadata["user"]) == 16 and len(metadata["session"]) == 16 and metadata["model"] == "small-model"
    everything = repr(sent)
    assert "buy milk" in everything                                 # the trace does hold the conversation
    assert "sk-model-secret" not in everything and "sk-small-secret" not in everything
    assert USER not in everything and THREAD not in everything      # who it was is only there as a hash
