"""
Setting up a run and playing sessions.

A run lives in artifacts/sim/<name>/: run.json (where and how), users/<id>.json
(each user's account, archetype and life) and events.jsonl (everything that
happened, one event per line). Session tokens stay in the accounts file and are
never copied into the run.
"""
from __future__ import annotations

import fcntl
import json
import random
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Optional
from zoneinfo import ZoneInfo

from evals.paths import API_ROOT
from evals.sim.archetypes import ARCHETYPES, Archetype, archetype_for
from evals.sim.brain import LIFE_SEEDS, Brain, persona_context
from evals.sim.client import KairoClient
from evals.sim.models import Card, Life, View

RUNS = API_ROOT.parents[1] / "artifacts" / "sim"
DAILY_MESSAGES = 9   # a registered account has 10 credits a day; keep one for the person checking by hand


class RunError(RuntimeError):
    pass


@dataclass
class SimUser:
    id: str
    email: str
    user_id: str
    archetype: Archetype
    life: Life


class Run:
    def __init__(self, name: str, root: Path = RUNS) -> None:
        self.dir = root / name
        self.events = self.dir / "events.jsonl"

    @property
    def settings(self) -> dict[str, Any]:
        path = self.dir / "run.json"
        if not path.exists():
            raise RunError(f"no run at {self.dir}; create it with `init`")
        return json.loads(path.read_text(encoding="utf-8"))

    def users(self) -> list[SimUser]:
        users = []
        for path in sorted((self.dir / "users").glob("*.json")):
            raw = json.loads(path.read_text(encoding="utf-8"))
            users.append(SimUser(id=raw["id"], email=raw["email"], user_id=raw["user_id"],
                                 archetype=ARCHETYPES[raw["archetype"]], life=Life.model_validate(raw["life"])))
        return users

    @contextmanager
    def lock(self) -> Iterator[None]:
        """Only one process plays a run at a time; two at once share chat threads and the daily budget."""
        if not self.dir.exists():
            raise RunError(f"no run at {self.dir}; create it with `init`")
        with open(self.dir / ".lock", "w") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RunError(f"another process is playing {self.dir.name}; wait for it to finish") from None
            yield

    def log(self, event: dict[str, Any]) -> None:
        with open(self.events, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": datetime.now().astimezone().isoformat(), **event}, ensure_ascii=False) + "\n")

    def read(self) -> Iterator[dict[str, Any]]:
        if not self.events.exists():
            return
        with open(self.events, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def read_accounts(path: str | Path) -> list[dict[str, str]]:
    """The JSON lines `python -m kairo.api.sim_accounts create` printed."""
    accounts = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    for account in accounts:
        if not {"email", "user_id", "session_token"} <= account.keys():
            raise RunError(f"{path} is not the output of `sim_accounts create`")
    return accounts


def init_run(run: Run, *, accounts_path: str, base_url: str, model: str, timezone: str, brain: Brain,
             count: Optional[int] = None, today: Optional[date] = None,
             model_base_url: Optional[str] = None) -> list[SimUser]:
    if run.dir.exists():
        raise RunError(f"{run.dir} already exists; pick another --name")
    accounts = read_accounts(accounts_path)[:count]
    today = today or datetime.now(ZoneInfo(timezone)).date()
    users = []
    for index, account in enumerate(accounts):
        archetype = archetype_for(index)
        life = brain.life(archetype, LIFE_SEEDS[index % len(LIFE_SEEDS)], today.strftime("%A"))
        users.append(SimUser(id=account["email"].split("@")[0], email=account["email"],
                             user_id=account["user_id"], archetype=archetype, life=life))
    (run.dir / "users").mkdir(parents=True)
    run_settings = {"base_url": base_url, "accounts": str(Path(accounts_path).expanduser().resolve()),
                    "model": model, "model_base_url": model_base_url, "timezone": timezone,
                    "started_on": today.isoformat()}
    (run.dir / "run.json").write_text(json.dumps(run_settings, indent=1), encoding="utf-8")
    for user in users:
        (run.dir / "users" / f"{user.id}.json").write_text(json.dumps({
            "id": user.id, "email": user.email, "user_id": user.user_id,
            "archetype": user.archetype.key, "life": user.life.model_dump(),
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    return users


def _messages_today(run: Run, user: SimUser, today: str) -> int:
    return sum(1 for e in run.read()
               if e.get("user") == user.id and e.get("type") == "reply" and e.get("date") == today)


def _history(run: Run, user: SimUser) -> list[dict[str, Any]]:
    return [{"date": e["date"], "summary": e["diary"]["summary"]}
            for e in run.read() if e.get("user") == user.id and e.get("type") == "diary"]


def _show(view: View) -> str:
    if view.error:
        return f"(Kairo would not load: {view.error})"
    return ("Calendar, next seven days: " + json.dumps(view.upcoming, ensure_ascii=False)
            + "\nOpen tasks: " + json.dumps(view.tasks, ensure_ascii=False)
            + "\nApproval cards waiting: " + json.dumps([c.model_dump() for c in view.pending], ensure_ascii=False))


def play_session(run: Run, user: SimUser, client: KairoClient, brain: Brain, *,
                 now: datetime, day: int, budget: int) -> str:
    """One visit: look, plan, act until done or out of messages, then write the diary. Returns the session id."""
    session = uuid.uuid4().hex[:12]
    today = now.date().isoformat()
    thread = str(uuid.uuid5(uuid.NAMESPACE_URL, f"kairo-sim/{user.user_id}/{today}"))  # one chat a day, like reopening the app
    base = {"user": user.id, "archetype": user.archetype.key, "session": session, "date": today, "day": day}

    def log(event_type: str, **fields: Any) -> None:
        run.log({**base, "type": event_type, **fields})

    context = persona_context(user.archetype, user.life, now.strftime("%A %Y-%m-%d %H:%M"), day, _history(run, user))
    view = client.view()
    log("session_start", budget=budget)
    log("look", view=view.model_dump())
    transcript: list[str] = []
    cards: dict[str, Card] = {c.id: c for c in view.pending}
    sent = 0
    try:
        plan = brain.plan(context + "\nWhat Kairo shows you:\n" + _show(view))
        log("plan", plan=plan.model_dump())
        for _step in range(budget * 2 + 2):
            left = budget - sent
            prompt = (context + f"\nYour goals this session: {plan.goals}. Mood: {plan.mood}\n"
                      + "\nWhat Kairo showed when you last looked:\n" + _show(view)
                      + "\n\nThis session so far:\n" + ("\n".join(transcript) or "(nothing yet)")
                      + f"\n\nApproval cards on screen: {[c.model_dump() for c in cards.values()]}"
                      + f"\nYou can send at most {left} more message(s) or button presses this session.")
            action = brain.act(prompt)
            log("action", action=action.model_dump())
            if action.kind == "leave":
                break
            if action.kind == "check":
                view = client.view()
                log("look", view=view.model_dump())
                transcript.append("(you looked at your calendar, tasks and approvals)")
                continue
            if left <= 0:
                transcript.append("(you are out of messages for this session)")
                break
            if action.kind in ("approve", "reject"):
                if action.approval_id not in cards:
                    transcript.append(f"(there is no card with id {action.approval_id!r} on screen)")
                    continue
                text = f"{action.kind} {action.approval_id}"
                cards.pop(action.approval_id)
            else:
                text = action.text.strip()
                if not text:
                    continue
            reply = client.say(text, thread)
            sent += 1
            log("reply", sent=text, intent=action.intent, expects=action.expects, kind=action.kind,
                reply=reply.text, status=reply.status, outcome=reply.outcome, error=reply.error,
                seconds=reply.seconds, cards=[c.model_dump() for c in reply.cards])
            transcript.append(f"You ({action.kind}): {text}\nKairo: {reply.text or reply.error}")
            cards.update({c.id: c for c in reply.cards})
            if reply.out_of_credits:
                transcript.append("(Kairo said you are out of messages for today)")
                break
        view = client.view()
        log("look", view=view.model_dump(), final=True)
        diary = brain.diary(context + f"\nYour goals this session were: {plan.goals}\n\nWhat happened:\n"
                            + ("\n".join(transcript) or "(you did nothing)")
                            + "\n\nWhat Kairo shows now:\n" + _show(view))
        log("diary", diary=diary.model_dump())
    except Exception as exc:  # a failing model call ends this session, not the whole run; it is logged
        log("sim_error", error=f"{type(exc).__name__}: {exc}")
    log("session_end", messages=sent)
    return session


def run_sessions(run: Run, brain: Brain, *, chance: float, jitter_minutes: float = 0.0,
                 only: Optional[list[str]] = None, rng: Optional[random.Random] = None,
                 client_for: Optional[Callable[[str], KairoClient]] = None,
                 sleep: Callable[[float], None] = time.sleep, now: Optional[datetime] = None) -> list[str]:
    """Each user drops in with probability `chance`. Returns the ids of the users who had a session."""
    settings = run.settings
    rng = rng or random.Random()
    tokens = {a["email"]: a["session_token"] for a in read_accounts(settings["accounts"])}
    users = [u for u in run.users() if not only or u.id in only]
    played = []
    for user in users:
        if rng.random() >= chance:
            continue
        if jitter_minutes > 0:
            sleep(rng.uniform(0, jitter_minutes * 60 / max(1, len(users))))
        moment = now or datetime.now(ZoneInfo(settings["timezone"]))
        today = moment.date()
        day = (today - date.fromisoformat(settings["started_on"])).days + 1
        budget = min(user.archetype.max_messages, DAILY_MESSAGES - _messages_today(run, user, today.isoformat()))
        if budget <= 0:
            continue
        if user.email not in tokens:
            raise RunError(f"{user.email} is not in {settings['accounts']}")
        client = client_for(tokens[user.email]) if client_for else KairoClient(
            settings["base_url"], tokens[user.email], settings["timezone"])
        try:
            play_session(run, user, client, brain, now=moment, day=day, budget=budget)
        finally:
            client.close()
        played.append(user.id)
    return played
