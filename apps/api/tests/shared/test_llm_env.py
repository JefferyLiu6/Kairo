from __future__ import annotations

import pytest

from kairo.core.llm_env import DEFAULT_OPENAI_MODEL, build_llm, load_default_llm_from_env, reasoning_effort


def _clear_llm_env(monkeypatch) -> None:
    for key in (
        "OLLAMA",
        "OLLAMA_API_KEY",
        "OLLAMA_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "ANTHROPIC_API_KEY",
        "MODEL",
    ):
        monkeypatch.delenv(key, raising=False)


def test_openai_key_beats_incidental_ollama_base_url(monkeypatch):
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("MODEL", "gpt-4o-mini")

    config = load_default_llm_from_env()

    assert config["provider"] == "openai"
    assert config["api_key"] == "sk-test"
    assert config["base_url"] == "https://api.openai.com/v1"


def test_explicit_ollama_flag_beats_openai_key(monkeypatch):
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("OLLAMA", "1")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")

    config = load_default_llm_from_env()

    assert config["provider"] == "ollama"
    assert config["api_key"] is None
    assert config["base_url"] == "http://127.0.0.1:11434"


def test_bare_ollama_base_url_selects_local_ollama(monkeypatch):
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

    config = load_default_llm_from_env()

    assert config["provider"] == "ollama"
    assert config["api_key"] is None
    assert config["base_url"] == "http://127.0.0.1:11434"


def test_openai_defaults_to_gpt_6_luna(monkeypatch):
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")

    assert load_default_llm_from_env()["model"] == DEFAULT_OPENAI_MODEL == "gpt-6-luna"


@pytest.mark.parametrize(("setting", "model", "sent"), [
    (None, "gpt-6-luna", "none"),     # it refuses function tools on Chat Completions with reasoning on
    (None, "gpt-4o-mini", None),      # a model without reasoning rejects the field
    ("low", "gpt-6.2-sol", "low"),
    ("", "gpt-6-luna", None),
])
def test_reasoning_effort_is_sent_only_where_it_is_wanted(monkeypatch, setting, model, sent):
    monkeypatch.delenv("REASONING_EFFORT", raising=False)
    if setting is not None:
        monkeypatch.setenv("REASONING_EFFORT", setting)

    assert reasoning_effort(model) == sent
    llm = build_llm("openai", model, "sk-test", None, counted=False)
    assert llm.reasoning_effort == sent
