"""
The operator's view of the service: what is recorded about each request, and the route that reads it back.

`RecordRequests` writes one content-free row per answered request to the ops store
(kairo/storage/ops_store.py). `/ops/stats` gives the last days of it, with what has gone
wrong in the last hour, to an admin: an account whose email is in ADMIN_EMAILS and that has
two-step sign-in on. What else an admin can do is in kairo/api/admin.py.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Query, Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kairo.api.auth import require_admin
from kairo.storage import admin_store, ops_store

router = APIRouter(prefix="/ops", tags=["ops"])


class RecordRequests:
    """Record each request's route, status and time to the last byte of its reply.

    The route is the pattern that matched ("/personal-manager/sessions/{session_id}"), so no id
    from an address is stored, and a request that matched no route is not recorded at all. Health
    checks are left out: a monitor asking every minute would drown everything else.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500        # what the client gets if the app raises before answering

        async def watched(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, watched)
        finally:
            route = getattr(scope.get("route"), "path", "")
            if route and not route.startswith("/health"):
                ops_store.record_request(route, status, (time.perf_counter() - started) * 1000)


@router.get("/stats")
def stats(request: Request, days: int = Query(default=7, ge=1, le=ops_store.RETENTION_DAYS)) -> dict:
    user = require_admin(request)
    data_dir = os.environ.get("DATA_DIR", "./data")
    admin_store.record(data_dir, admin_store.Admin(id=user.id, email=user.email), "stats.view", "", f"{days} days")
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "days": ops_store.as_json(ops_store.daily_stats(data_dir, days)),
        "alerts": ops_store.alerts(data_dir),
        "prices_set": bool(ops_store.model_prices()),
        "off": [switch.name for switch in admin_store.switches(data_dir) if switch.off],
        "open_reports": admin_store.open_feedback_count(data_dir),
    }
