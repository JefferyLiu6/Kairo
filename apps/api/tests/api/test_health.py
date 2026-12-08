"""/health says the process is up; /health/ready says whether chat can work."""
from __future__ import annotations

from collections import namedtuple

import httpx
import pytest
from fastapi.testclient import TestClient

from kairo.api import health
from kairo.api.app import app
from kairo.storage.user_store import init_users_db

Usage = namedtuple("Usage", "total used free")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GOOGLE_CALENDAR_BACKGROUND_SYNC_SECONDS", "0")
    for name in ("OLLAMA_API_KEY", "OLLAMA", "OLLAMA_BASE_URL", "ANTHROPIC_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret")
    health.forget_probe()
    init_users_db(str(tmp_path))
    with TestClient(app) as c:
        yield c


def provider_answers(monkeypatch, status: int = 200) -> list[tuple[str, dict]]:
    """Stand in for the model provider. Returns the requests it was sent."""
    asked: list[tuple[str, dict]] = []

    def get(url, headers=None, timeout=None):
        asked.append((url, dict(headers or {})))
        return httpx.Response(status)

    monkeypatch.setattr(health.httpx, "get", get)
    return asked


def test_health_answers_without_asking_anything(client, monkeypatch):
    asked = provider_answers(monkeypatch)
    assert client.get("/health").json() == {"status": "ok"}
    assert asked == []


def test_ready_when_storage_disk_and_model_all_work(client, monkeypatch):
    asked = provider_answers(monkeypatch)
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"storage": "ok", "disk": "ok", "model": "ok"}}
    assert asked == [("https://api.openai.com/v1/models", {"Authorization": "Bearer sk-test-secret"})]


@pytest.mark.parametrize("status, said", [(401, "provider rejected the key"), (403, "provider rejected the key"),
                                          (500, "provider answered 500")])
def test_not_ready_when_the_provider_refuses(client, monkeypatch, status, said):
    provider_answers(monkeypatch, status)
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "failing", "checks": {"storage": "ok", "disk": "ok", "model": said}}
    assert "sk-test-secret" not in response.text


def test_not_ready_when_the_provider_cannot_be_reached(client, monkeypatch):
    def get(url, headers=None, timeout=None):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(health.httpx, "get", get)
    response = client.get("/health/ready")
    assert response.status_code == 503 and response.json()["checks"]["model"] == "provider unreachable"


def test_not_ready_without_a_model_provider(client, monkeypatch):
    asked = provider_answers(monkeypatch)
    monkeypatch.delenv("OPENAI_API_KEY")
    response = client.get("/health/ready")
    assert response.status_code == 503 and response.json()["checks"]["model"] == "no model provider configured"
    assert asked == []


def test_the_provider_is_asked_once_however_often_the_route_is_called(client, monkeypatch):
    asked = provider_answers(monkeypatch)
    for _ in range(5):
        assert client.get("/health/ready").status_code == 200
    assert len(asked) == 1


def test_a_changed_key_is_checked_at_once(client, monkeypatch):
    asked = provider_answers(monkeypatch)
    client.get("/health/ready")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-new")
    client.get("/health/ready")
    assert [headers["Authorization"] for _url, headers in asked] == ["Bearer sk-test-secret", "Bearer sk-new"]


def test_anthropic_and_ollama_are_asked_their_own_way(monkeypatch):
    assert health.model_list_request({"provider": "anthropic", "api_key": "k", "base_url": None}) == (
        "https://api.anthropic.com/v1/models", {"x-api-key": "k", "anthropic-version": "2023-06-01"})
    assert health.model_list_request({"provider": "ollama", "api_key": None, "base_url": "http://127.0.0.1:11434"}) == (
        "http://127.0.0.1:11434/api/tags", {})


def test_not_ready_when_the_disk_is_nearly_full(client, monkeypatch):
    provider_answers(monkeypatch)
    monkeypatch.setattr(health.shutil, "disk_usage", lambda _path: Usage(10**10, 10**10, 50 * 1024 * 1024))
    response = client.get("/health/ready")
    assert response.status_code == 503 and response.json()["checks"]["disk"] == "under 200 MB free"
    monkeypatch.setenv("HEALTH_MIN_FREE_MB", "20")
    assert client.get("/health/ready").json()["checks"]["disk"] == "ok"


def test_not_ready_when_the_account_database_is_gone(client, monkeypatch, tmp_path):
    provider_answers(monkeypatch)
    (tmp_path / "users.db").unlink()
    response = client.get("/health/ready")
    assert response.status_code == 503 and response.json()["checks"]["storage"] == "no account database"
