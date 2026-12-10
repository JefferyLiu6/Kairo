"""
A client for the online Kairo that behaves like the web app.

It signs in with a sim account's session cookie, sends messages to
/orchestrator/stream with a CSRF token and an Idempotency-Key, and presses an
approval card's button the way the web app does: by sending `approve <id>` or
`reject <id>` as a message. Its reads are the web app's panels: upcoming
events, open tasks and pending approvals.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

import httpx

from evals.sim.models import Card, View

# The card the web app draws from a reply (apps/web/src/approval.ts).
VIEW_DAYS = 7     # how far ahead a simulated user sees the calendar, as the web app's week view does

_CARD = re.compile(r"(?:^|\s)Approval required \[([a-f0-9]+)\]:\s*(.+?)\s*\n[ \t]*Risk:\s*(\w+)\.", re.I | re.S)


def cards_in(reply: str) -> list[Card]:
    return [Card(id=m.group(1), summary=m.group(2).strip(), risk=m.group(3).lower()) for m in _CARD.finditer(reply)]


@dataclass
class Reply:
    text: str = ""
    status: int = 0
    outcome: Optional[str] = None       # "acted" when the turn changed something
    error: Optional[str] = None         # what went wrong, if the turn did not complete
    seconds: float = 0.0
    progress: list[str] = field(default_factory=list)

    @property
    def cards(self) -> list[Card]:
        return cards_in(self.text)

    @property
    def out_of_credits(self) -> bool:
        return self.status == 402


class KairoClient:
    def __init__(self, base_url: str, session_token: str, timezone: str, *,
                 http: Optional[httpx.Client] = None, timeout: float = 180.0) -> None:
        """`http` replaces the HTTP client (tests pass one bound to a fake or in-process server)."""
        self._owns_http = http is None
        self._http = http or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)
        self._http.cookies.set("kairo_session", session_token)
        self._http.headers.update({"X-Timezone": timezone, "User-Agent": "kairo-sim/1"})
        self._csrf = ""

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def csrf(self) -> str:
        if not self._csrf:
            response = self._http.get("/auth/csrf")
            response.raise_for_status()
            self._csrf = response.json()["csrf_token"]
        return self._csrf

    def say(self, message: str, thread_id: str) -> Reply:
        started = time.monotonic()
        reply = Reply()
        try:
            headers = {"Content-Type": "application/json", "X-CSRF-Token": self.csrf(),
                       "Idempotency-Key": str(uuid.uuid4())}
            body = {"message": message, "session_id": thread_id}
            with self._http.stream("POST", "/orchestrator/stream", json=body, headers=headers) as response:
                reply.status = response.status_code
                if response.status_code != 200:
                    response.read()
                    reply.error = _detail(response)
                    if response.status_code == 403:
                        self._csrf = ""
                    return reply
                finished = False
                for line in response.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:]
                    if data == "[DONE]":
                        finished = True
                        break
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(event.get("token"), str):
                        reply.text += event["token"]
                    if isinstance(event.get("progress"), str):
                        reply.progress.append(event["progress"])
                    if isinstance(event.get("outcome"), str):
                        reply.outcome = event["outcome"]
                    if event.get("type") == "error":
                        reply.error = str(event.get("data", "error"))
                if not finished and reply.error is None:
                    reply.error = "stream ended without [DONE]"
        except httpx.HTTPError as exc:
            reply.error = f"{type(exc).__name__}: {exc}"
        finally:
            reply.seconds = round(time.monotonic() - started, 2)
        return reply

    def view(self) -> View:
        """The calendar's next seven days, open tasks and pending approvals.

        A week, because the web app's calendar shows one: with two days a user who had asked for
        something on Friday could not see it on Monday, and wrote it down as not done."""
        try:
            upcoming = self._get("/personal-manager/upcoming", days=VIEW_DAYS).get("events", [])
            tasks = self._get("/personal-manager/tasks").get("tasks", [])
            approvals = self._get("/personal-manager/approvals").get("approvals", [])
        except httpx.HTTPError as exc:
            return View(error=f"{type(exc).__name__}: {exc}")
        pending = [Card(id=a["id"], summary=a.get("summary", ""), risk=a.get("riskLevel", ""))
                   for a in approvals if a.get("status") == "pending"]
        return View(
            upcoming=[{k: e.get(k) for k in ("title", "date", "start", "end")} for e in upcoming],
            tasks=[{k: t.get(k) for k in ("title", "due")} for t in tasks],
            pending=pending,
        )

    def _get(self, path: str, **params: object) -> dict:
        response = self._http.get(path, params=params or None)
        response.raise_for_status()
        return response.json()


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return f"{response.status_code}: {detail or response.text[:200]}"
