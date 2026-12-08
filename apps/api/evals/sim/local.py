"""
A compressed week: the same simulated users against a local Kairo whose clock is moved to each session.

The online Kairo runs on the real clock and gives each account 10 credits per
real day, so a week there takes a week. Here the real app runs in this process
(the same routes, gate, approvals and stores as production) with its own data
directory under the run, and the clock is set to each session's time: day 1 at
08:30, 13:00 and 20:30, then day 2, and so on. Kairo, the simulated users,
credit refills and approval expiry all see that time. Production is not touched.

Kairo's model is set explicitly (`--kairo-model`), because Kairo picks a
provider from whichever keys are in the environment and the simulating model's
key would otherwise win.

`trace` names a LangSmith project to send every model call of the week to, with
its full input and output: the users are invented, so there is nothing to hide,
and a trace without the text cannot explain a wrong reply. It is off otherwise.
"""
from __future__ import annotations

import json
import os
import secrets
import time
from contextlib import contextmanager
from datetime import date, datetime, time as clock_time, timedelta
from pathlib import Path
from typing import Callable, ContextManager, Iterator, Optional
from zoneinfo import ZoneInfo

import httpx
import time_machine

from evals.sim.brain import Brain
from evals.sim.client import KairoClient
from evals.sim.run import Run, RunError, run_sessions
from kairo.core.llm_env import load_default_llm_from_env

DEFAULT_SLOTS = ("08:30", "13:00", "20:30")
# Settings that make Kairo choose a provider, in the order it checks them (kairo.core.llm_env).
_PROVIDER_KEYS = ("OLLAMA_API_KEY", "OLLAMA", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OLLAMA_BASE_URL")
_KEEP = {"anthropic": {"ANTHROPIC_API_KEY"}, "openai": {"OPENAI_API_KEY"}, "ollama": {"OLLAMA_API_KEY", "OLLAMA", "OLLAMA_BASE_URL"}}


@contextmanager
def _environment(settings: dict[str, str], hidden: set[str]) -> Iterator[None]:
    names = set(settings) | hidden
    saved = {name: os.environ.get(name) for name in names}
    for name in hidden:
        os.environ.pop(name, None)
    os.environ.update(settings)
    time.tzset()
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        time.tzset()


def _tracing(project: Optional[str]) -> dict[str, str]:
    """The LangSmith settings for a run: off, or everything sent to `project` in full."""
    if not project:
        return {"LANGSMITH_TRACING": "false"}
    if not os.environ.get("LANGSMITH_API_KEY", "").strip():
        raise RunError("tracing needs LANGSMITH_API_KEY in apps/api/.env")
    return {"LANGSMITH_TRACING": "true", "LANGSMITH_PROJECT": project,
            "LANGSMITH_HIDE_INPUTS": "false", "LANGSMITH_HIDE_OUTPUTS": "false"}


@contextmanager
def kairo_environment(data_dir: Path, timezone: str, kairo_model: str, trace: Optional[str] = None) -> Iterator[None]:
    """Settings for the in-process Kairo, with only `kairo_model`'s provider visible to it."""
    provider, _, model = kairo_model.partition(":")
    if provider not in _KEEP or not model:
        raise RunError("--kairo-model is provider:name with provider anthropic, openai or ollama")
    from cryptography.fernet import Fernet

    settings = {
        "DATA_DIR": str(data_dir), "VAULT_DIR": str(data_dir / "vault"), "MODEL": model,
        "SESSION_SECRET": secrets.token_hex(32), "AUTH_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "COOKIE_SECURE": "false", "TZ": timezone, "KAIRO_TIMEZONE": timezone, **_tracing(trace),
        "GOOGLE_CALENDAR_BACKGROUND_SYNC_SECONDS": "0", "TRUST_PROXY_HEADERS": "false",
        # Every simulated user shares one address here; online they would not share a per-address limit.
        "RATE_LIMIT_RPM": "1000", "AUTH_CSRF_RATE_LIMIT_RPM": "1000",
    }
    hidden = (set(_PROVIDER_KEYS) - _KEEP[provider]) | {"PM_MODEL", "LANGCHAIN_TRACING_V2"}
    with _environment(settings, hidden):
        _check_model(kairo_model)
        yield


def _check_model(kairo_model: str) -> None:
    provider, _, model = kairo_model.partition(":")
    chosen = load_default_llm_from_env()
    if (chosen.get("provider"), chosen.get("model")) != (provider, model):
        raise RunError(f"Kairo would run on {chosen.get('provider')}:{chosen.get('model')}, not {kairo_model}; "
                       f"is the {provider} key in apps/api/.env?")


@contextmanager
def local_kairo(data_dir: Path, timezone: str, kairo_model: str, trace: Optional[str] = None) -> Iterator[httpx.Client]:
    """The real app, in this process, as an HTTP client."""
    from fastapi.testclient import TestClient

    # Importing the app loads apps/api/.env into the environment, which would bring back the keys
    # kairo_environment hides; import it first so the hiding comes after.
    from kairo.api.app import app

    with kairo_environment(data_dir, timezone, kairo_model, trace):
        try:
            with TestClient(app) as http:
                _check_model(kairo_model)
                yield http
        finally:
            if trace:
                # Traces are sent from a background thread; a week that ends now would lose the last ones.
                from langchain_core.tracers.langchain import wait_for_all_tracers
                wait_for_all_tracers()


def init_local(run: Run, *, lives_from: Run, model: str, kairo_model: str, start: Optional[date] = None) -> int:
    """A local run with the users and lives of an existing run, and fresh local accounts for them."""
    from kairo.api.sim_accounts import create_sim_accounts

    if run.dir.exists():
        raise RunError(f"{run.dir} already exists; pick another --name")
    source = lives_from.settings
    users = sorted((lives_from.dir / "users").glob("*.json"))
    if not users:
        raise RunError(f"{lives_from.dir} has no users")
    timezone = source["timezone"]
    start = start or date.fromisoformat(source["started_on"])  # the lives' surprises are dated from it
    data_dir = run.dir / "kairo-data"
    (run.dir / "users").mkdir(parents=True)
    with kairo_environment(data_dir, timezone, kairo_model), \
            time_machine.travel(datetime.combine(start, clock_time(7, 0), ZoneInfo(timezone)), tick=False):
        accounts = create_sim_accounts(str(data_dir), len(users))
    accounts_file = run.dir / "kairo-data" / "accounts.json"
    accounts_file.write_text("".join(json.dumps(a) + "\n" for a in accounts), encoding="utf-8")
    accounts_file.chmod(0o600)
    for path, account in zip(users, accounts):
        user = json.loads(path.read_text(encoding="utf-8"))
        user.update(id=account["email"].split("@")[0], email=account["email"], user_id=account["user_id"])
        (run.dir / "users" / f"{user['id']}.json").write_text(json.dumps(user, ensure_ascii=False, indent=1),
                                                              encoding="utf-8")
    (run.dir / "run.json").write_text(json.dumps({
        "base_url": "local", "accounts": str(accounts_file.resolve()), "model": model,
        "model_base_url": source.get("model_base_url"), "kairo_model": kairo_model, "timezone": timezone,
        "started_on": start.isoformat(), "lives_from": lives_from.dir.name,
    }, indent=1), encoding="utf-8")
    return len(accounts)


def slot_times(start: date, timezone: str, days: int, slots: tuple[str, ...]) -> list[tuple[int, str, datetime]]:
    zone = ZoneInfo(timezone)
    return [(day, slot, datetime.combine(start + timedelta(days=day - 1), clock_time.fromisoformat(slot), zone))
            for day in range(1, days + 1) for slot in slots]


def run_week(run: Run, brain: Brain, *, days: int = 7, slots: tuple[str, ...] = DEFAULT_SLOTS, chance: float = 0.6,
             rng=None, on_slot: Optional[Callable[[int, str, list[str]], None]] = None,
             kairo: Optional[Callable[[], ContextManager[httpx.Client]]] = None, trace: Optional[str] = None) -> int:
    """Play every slot of the week that has not been played yet. Returns how many slots were played.

    A slot is recorded when it finishes, so a stopped week resumes at the first unfinished slot
    (its sessions so far are kept). `trace` is the LangSmith project the week's model calls go to.
    """
    settings = run.settings
    if settings.get("base_url") != "local":
        raise RunError(f"{run.dir.name} is an online run; make a local one with `init-local`")
    done = {(e["day"], e["slot"]) for e in run.read() if e.get("type") == "slot_done"}
    todo = [s for s in slot_times(date.fromisoformat(settings["started_on"]), settings["timezone"], days, slots)
            if (s[0], s[1]) not in done]
    if not todo:
        return 0
    kairo = kairo or (lambda: local_kairo(run.dir / "kairo-data", settings["timezone"], settings["kairo_model"], trace))
    with kairo() as http:
        def client_for(token: str) -> KairoClient:
            return KairoClient("http://testserver", token, settings["timezone"], http=http)

        for day, slot, moment in todo:
            with time_machine.travel(moment, tick=True):
                played = run_sessions(run, brain, chance=chance, rng=rng, client_for=client_for, now=moment)
            run.log({"type": "slot_done", "user": None, "session": None, "day": day, "slot": slot,
                     "date": moment.date().isoformat(), "played": played})
            if on_slot:
                on_slot(day, slot, played)
    return len(todo)

