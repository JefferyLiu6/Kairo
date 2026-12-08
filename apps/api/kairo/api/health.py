"""
Health checks.

`/health` says the process is up and answers at once; Docker and the web app use it.

`/health/ready` says whether chat can work: the account database opens, the data
disk has room, and the model provider accepts the configured key. It answers 503
when any of those fails, which is what an outside monitor watches for. The
provider is asked for its model list (a request that costs nothing), at most once
a minute however often the route is called, so the route cannot be used to send
traffic to the provider. The reply names each check and never a key, a model or
an address.

`/health/alerts` says whether the last hour went badly: too many failed requests or
turns, failed model calls, or slow turns (kairo/storage/ops_store.py has the limits).
It answers 503 with counts and nothing else. A monitor that cannot sign in watches
these two routes; the figures behind them are on the admin's page.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import threading
import time
from typing import Any, Optional

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from kairo.core.llm_env import load_default_llm_from_env
from kairo.storage import ops_store

router = APIRouter(tags=["health"])

PROBE_SECONDS = 60        # how long one answer from the model provider is reused
PROBE_TIMEOUT = 5         # seconds the provider is given to answer
MIN_FREE_MB = 200         # below this much free disk, HEALTH_MIN_FREE_MB unset, storage is about to fail

_lock = threading.Lock()
_probed: Optional[tuple[float, tuple, str]] = None    # when, for which settings, the result


def _data_dir() -> str:
    return os.environ.get("DATA_DIR", "./data")


def storage_check(data_dir: str) -> str:
    """Whether the account database opens and answers."""
    path = os.path.join(data_dir, "users.db")
    if not os.path.exists(path):
        return "no account database"
    try:
        db = sqlite3.connect(path, timeout=2)
        try:
            db.execute("SELECT 1 FROM users LIMIT 1").fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return "account database does not open"
    return "ok"


def disk_check(data_dir: str) -> str:
    """Whether the disk the data is on has room left."""
    try:
        wanted = max(0, int(os.environ.get("HEALTH_MIN_FREE_MB", MIN_FREE_MB)))
    except ValueError:
        wanted = MIN_FREE_MB
    try:
        free = shutil.disk_usage(data_dir).free // (1024 * 1024)
    except OSError:
        return "data directory is missing"
    return "ok" if free >= wanted else f"under {wanted} MB free"


def model_list_request(llm: dict[str, Any]) -> tuple[str, dict[str, str]]:
    """The provider's model-list request: a cheap call that fails on a bad key."""
    provider, key, base = llm["provider"], llm.get("api_key"), llm.get("base_url")
    if provider == "anthropic":
        return "https://api.anthropic.com/v1/models", {"x-api-key": key or "", "anthropic-version": "2023-06-01"}
    if provider == "ollama":
        return f"{base}/api/tags", {"Authorization": f"Bearer {key}"} if key else {}
    return f"{base}/models", {"Authorization": f"Bearer {key}"}


def probe_model(llm: dict[str, Any]) -> str:
    """Ask the configured provider for its models, to learn whether it would take a chat call."""
    if not llm:
        return "no model provider configured"
    url, headers = model_list_request(llm)
    try:
        status = httpx.get(url, headers=headers, timeout=PROBE_TIMEOUT).status_code
    except httpx.HTTPError:
        return "provider unreachable"
    if status in (401, 403):
        return "provider rejected the key"
    return "ok" if status < 400 else f"provider answered {status}"


def model_check() -> str:
    """`probe_model` for the configured provider, asked at most once every PROBE_SECONDS."""
    global _probed
    llm = load_default_llm_from_env()
    settings = (llm.get("provider"), llm.get("api_key"), llm.get("base_url"))
    with _lock:
        now = time.monotonic()
        if _probed is None or _probed[1] != settings or now - _probed[0] >= PROBE_SECONDS:
            _probed = (now, settings, probe_model(llm))
        return _probed[2]


def forget_probe() -> None:
    """Drop the remembered answer, so the next check asks the provider again."""
    global _probed
    with _lock:
        _probed = None


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
def ready() -> JSONResponse:
    data_dir = _data_dir()
    checks = {"storage": storage_check(data_dir), "disk": disk_check(data_dir), "model": model_check()}
    failing = any(result != "ok" for result in checks.values())
    return JSONResponse({"status": "failing" if failing else "ok", "checks": checks},
                        status_code=503 if failing else 200, headers={"Cache-Control": "no-store"})


@router.get("/health/alerts")
def recent_alerts() -> JSONResponse:
    found = ops_store.alerts(_data_dir())
    return JSONResponse({"status": "alerting" if found else "ok", "alerts": found},
                        status_code=503 if found else 200, headers={"Cache-Control": "no-store"})
