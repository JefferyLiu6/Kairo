"""Kairo FastAPI app — with user account system."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import importlib
import json
import logging
import os
import threading
import time
from datetime import date, datetime, timezone
from functools import lru_cache
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from kairo.utils.clock import CalendarTimezoneMiddleware
from kairo.api import turns
from kairo.storage import idempotency
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field, model_validator

from kairo.api.rate_limit import RateLimitRule, enforce_rate_limit, env_limit, request_ip_bucket, user_bucket
from kairo.core.llm_env import load_default_llm_from_env
from kairo.agents.config import PMConfig
from kairo.agents.personal_manager.agent import astream_pm, run_pm
from kairo.agents.approvals.preview import approval_response
from kairo.tools.calendar.google import GOOGLE_CALENDAR_EVENTS_SCOPE, GOOGLE_CALENDAR_READONLY_SCOPE
from kairo.tools.calendar.service import CalendarService, CalendarWriteUnavailableError
from kairo.storage.calendar_store import CalendarTokenKeyError, list_calendar_accounts, upsert_calendar_account
from kairo.storage.control_store import expire_due_approvals, get_approval_request, list_approval_requests, list_audit_events, list_all_audit_events
from kairo.storage.decision_log import list_turn_decisions, list_all_turn_decisions
from kairo.storage.store import ScheduleData, get_upcoming_events, load_schedule as _load_schedule, load_todos as _load_todos, save_schedule as _save_schedule
from kairo.agents.approvals.command import is_approval_command
from kairo.agents.approvals.flow import approve_pm_request, reject_pm_request
from kairo.core.domain.session import normalize_pm_session_id
from kairo.storage.user_store import User, consume_user_credit, init_users_db
from kairo.api.admin import router as admin_router
from kairo.api.auth import is_valid_csrf_token, refuse_if_off, require_user, router as auth_router
from kairo.api.health import router as health_router
from kairo.api.ops import RecordRequests, router as ops_router
from kairo.api import reminders
from kairo.core.observability.errors import configure_error_tracking
from kairo.core.observability.tracing import turn_metadata
from kairo.storage import admin_store, ops_store

_log = logging.getLogger(__name__)


def _load_dotenv_if_available() -> None:
    try:
        dotenv = importlib.import_module("dotenv")
    except ImportError:
        return
    dotenv.load_dotenv(dotenv.find_dotenv(usecwd=False), override=False)


_load_dotenv_if_available()
# Before the app is made, so the web framework is instrumented from its first request.
configure_error_tracking()


@contextlib.asynccontextmanager
async def _lifespan(application: FastAPI):
    from kairo.core.observability.agent_trace import ensure_agent_trace_logging
    ensure_agent_trace_logging()
    init_users_db(_service_data_dir())
    ops_store.start(_service_data_dir())
    interval = _calendar_background_sync_seconds()
    if interval > 0:
        global _calendar_auto_sync_thread
        _calendar_auto_sync_stop.clear()
        _calendar_auto_sync_thread = threading.Thread(
            target=_calendar_auto_sync_loop, daemon=True,
        )
        _calendar_auto_sync_thread.start()
    reminders.start(_service_data_dir())
    print("\n" + "=" * 56)
    print("  Kairo")
    print("  http://localhost:5173  ← open this in your browser")
    print("=" * 56 + "\n")
    yield
    ops_store.stop()
    reminders.stop()
    _calendar_auto_sync_stop.set()
    try:
        from kairo.utils.sync_executor import shutdown_sync_workers
        shutdown_sync_workers()
    except Exception:
        pass


def api_schema_url(raw: str = "") -> Optional[str]:
    """Where the API schema is served, given a raw API_DOCS value; None leaves it off.

    The schema lists every route and its fields. Nothing in the app reads it, so
    it is served, with the /docs and /redoc pages built from it, only on request.
    """
    return "/openapi.json" if raw.strip().lower() in {"1", "true", "yes"} else None


app = FastAPI(
    title="Kairo", version="2.0.0", lifespan=_lifespan,
    openapi_url=api_schema_url(os.environ.get("API_DOCS", "")),
)
app.include_router(auth_router)
app.include_router(health_router)
app.include_router(ops_router)
app.include_router(admin_router)
app.include_router(reminders.router)

# ── CORS ──────────────────────────────────────────────────────────────────────
# Credentials (cookies) must never be paired with a wildcard origin — the browser
# CORS spec forbids it, and Starlette works around it by reflecting the Origin header,
# which is equivalent to granting every site credentialed access.
#
# Rules:
#   CORS_ORIGINS unset or "*"  → allow_origins=["*"], allow_credentials=False
#                                (non-credentialed; fine for public read-only APIs;
#                                 local dev uses the Vite proxy so CORS never fires)
#   CORS_ORIGINS=https://…     → allow_origins=[explicit list], allow_credentials=True
#                                (production: set this to your frontend's exact origin)


def _cors_config(raw: str = "") -> tuple[list[str], bool]:
    """Return (allow_origins, allow_credentials) given a raw CORS_ORIGINS string.

    Invariant: allow_credentials is True only when origins is an explicit list.
    Never pair credentials with a wildcard — Starlette reflects the Origin header
    in that case, granting every site credentialed access.
    """
    val = raw.strip()
    if val and val != "*":
        origins = [o.strip().rstrip("/") for o in val.split(",") if o.strip()]
        if any("*" in origin for origin in origins):
            raise ValueError("CORS_ORIGINS cannot mix wildcard and credentialed origins")
        return (origins, True)
    return (["*"], False)


_cors_origins, _cors_credentials = _cors_config(os.environ.get("CORS_ORIGINS", ""))

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_cors_credentials,
    allow_methods=["*"],
    allow_headers=["*", "X-CSRF-Token"],
    expose_headers=["*"],
)


_CSRF_EXEMPT_PATHS = {
    "/auth/signup", "/auth/login", "/auth/demo", "/auth/verification/request",
    "/auth/verification/confirm", "/auth/password/forgot", "/auth/password/reset", reminders.OFF_PATH,
    "/auth/invite/look", "/auth/invite/accept",
}

app.add_middleware(CalendarTimezoneMiddleware)


@app.middleware("http")
async def _csrf_middleware(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        # Signup, login, and demo are pre-auth — no CSRF token exists yet.
        # All other state-changing routes (including /auth/logout) require one.
        if request.url.path in _CSRF_EXEMPT_PATHS:
            # Pre-auth browser requests cannot supply a session-bound token.
            # Require JSON (not a simple HTML form) and validate supplied Origin.
            if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                return JSONResponse({"detail": "Content-Type must be application/json"}, status_code=415)
            origin = request.headers.get("origin")
            allowed = {str(request.base_url).rstrip("/"), *_cors_origins}
            if origin is not None and (origin == "null" or origin not in allowed):
                return JSONResponse({"detail": "Untrusted request origin"}, status_code=403)
        else:
            token = request.headers.get("X-CSRF-Token", "")
            if not is_valid_csrf_token(token, request):
                return JSONResponse({"detail": "Invalid or missing CSRF token"}, status_code=403)
    response = await call_next(request)
    if request.url.path.startswith(("/auth/", "/personal-manager/", "/orchestrator/", "/ops/")):
        response.headers["Cache-Control"] = "no-store"
    return response

# Added last, so it is outermost: it times the whole request and sees the status the client got.
app.add_middleware(RecordRequests)

# ── Rate limiting ─────────────────────────────────────────────────────────────
# SQLite-backed limits survive process restarts. A high-scale multi-worker setup
# should move this to Redis, but SQLite is enough for a single-process demo.

def _pm_rules(user: User) -> list[RateLimitRule]:
    if user.is_demo:
        return [
            RateLimitRule(env_limit("PM_DEMO_RATE_LIMIT_RPM", 20), 60, "pm/demo/minute"),
            RateLimitRule(env_limit("PM_DEMO_RATE_LIMIT_DAILY", 100), 86400, "pm/demo/day"),
        ]
    return [RateLimitRule(env_limit("RATE_LIMIT_RPM", 60), 60, "pm/minute")]


def _rate_limit(request: Request, user: User | None = None) -> None:
    buckets = [request_ip_bucket(request, "pm_ip")]
    rules = [RateLimitRule(env_limit("RATE_LIMIT_RPM", 60), 60, "pm/minute")]
    if user is not None:
        buckets.append(user_bucket(user.id, "pm_user"))
        rules = _pm_rules(user)
    enforce_rate_limit(
        _service_data_dir(),
        buckets,
        rules,
        detail="Rate limit exceeded",
    )


def _consume_credit_or_402(user: User) -> int:
    remaining = consume_user_credit(_service_data_dir(), user.id)
    if remaining is None:
        raise HTTPException(
            status_code=402,
            detail=(
                "No credits remaining. Create a new account or try a demo session later."
                if user.is_demo
                else "No credits left today. Credits refill at 00:00 UTC."
            ),
        )
    user.credits_remaining = remaining
    return remaining


# ── Helpers ───────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _llm_defaults() -> tuple[str, str, Optional[str], Optional[str]]:
    d = load_default_llm_from_env()
    if d:
        return (d["provider"], d["model"], d["api_key"], d["base_url"])
    return ("anthropic", "claude-haiku-4-5-20251001", None, None)


def _service_data_dir() -> str:
    return os.environ.get("DATA_DIR", "./data")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _google_calendar_scope() -> str:
    raw = os.environ.get("GOOGLE_CALENDAR_SCOPE", "").strip()
    if raw:
        return raw
    write_enabled = os.environ.get("GOOGLE_CALENDAR_WRITE_ENABLED", "").strip().lower()
    if write_enabled in {"1", "true", "yes"}:
        return GOOGLE_CALENDAR_EVENTS_SCOPE
    return GOOGLE_CALENDAR_READONLY_SCOPE


def _google_calendar_redirect_uri() -> str:
    explicit = os.environ.get("GOOGLE_CALENDAR_REDIRECT_URI", "").strip()
    if explicit:
        return explicit
    public = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
    if public:
        return f"{public}/personal-manager/google-calendar/callback"
    port = os.environ.get("AGENT_PORT", "8766")
    return f"http://127.0.0.1:{port}/personal-manager/google-calendar/callback"


def _google_state_secret() -> str:
    secret = (
        os.environ.get("SESSION_SECRET", "").strip()
        or os.environ.get("GOOGLE_CALENDAR_STATE_SECRET", "").strip()
        or os.environ.get("GOOGLE_CALENDAR_CLIENT_SECRET", "").strip()
    )
    if not secret:
        raise HTTPException(status_code=503, detail="SESSION_SECRET is required")
    return secret


def _sign_google_state(user_id: str, *, ttl_seconds: int = 600) -> str:
    payload = {
        "userId": user_id,
        "exp": int(time.time()) + ttl_seconds,
        "nonce": os.urandom(8).hex(),
    }
    raw = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    sig = hmac.new(_google_state_secret().encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def _verify_google_state(state: str) -> str:
    """Returns user_id."""
    try:
        raw, sig = state.split(".", 1)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid OAuth state")
    expected = hmac.new(_google_state_secret().encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(status_code=400, detail="Invalid OAuth state")
    padded = raw + ("=" * (-len(raw) % 4))
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid OAuth state")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=400, detail="Expired OAuth state")
    return str(payload.get("userId", ""))


def _build_google_oauth_flow(scopes: list[str]):
    try:
        from google_auth_oauthlib.flow import Flow
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="Google Calendar is not set up on this server.") from exc
    client_id = os.environ.get("GOOGLE_CALENDAR_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GOOGLE_CALENDAR_CLIENT_SECRET", "").strip()
    redirect_uri = _google_calendar_redirect_uri()
    if not client_id or not client_secret:
        raise HTTPException(status_code=503, detail="GOOGLE_CALENDAR_CLIENT_ID and CLIENT_SECRET required")
    if redirect_uri.startswith(("http://127.0.0.1", "http://localhost")):
        os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
    flow = Flow.from_client_config(
        {"web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri],
        }},
        scopes=scopes,
        autogenerate_code_verifier=False,
    )
    flow.redirect_uri = redirect_uri
    return flow


def _sync_result_response(result) -> dict:
    return {"accountId": result.account_id, "provider": result.provider,
            "synced": result.synced, "fullSync": result.full_sync}


def _parse_calendar_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid date: {value}")


def _calendar_event_response(event) -> dict:
    return {"id": event.id, "accountId": event.account_id, "provider": event.provider,
            "providerEventId": event.provider_event_id, "title": event.title,
            "startAt": event.start_at, "endAt": event.end_at, "timezone": event.timezone,
            "status": event.status, "notes": event.notes, "location": event.location}


def _calendar_event_response_from_event(event) -> dict:
    return {"id": event.id, "accountId": event.account_id, "provider": event.provider,
            "providerEventId": event.provider_event_id, "title": event.title,
            "startAt": event.start_at.isoformat() if event.start_at else "",
            "endAt": event.end_at.isoformat() if event.end_at else "",
            "timezone": event.timezone, "status": event.status,
            "notes": event.notes, "location": event.location,
            "updatedAt": datetime.now(timezone.utc).isoformat()}


# ── Background Google Calendar auto-sync ──────────────────────────────────────

_calendar_auto_sync_stop = threading.Event()
_calendar_auto_sync_thread: Optional[threading.Thread] = None


def _calendar_background_sync_seconds() -> int:
    raw = os.environ.get("GOOGLE_CALENDAR_BACKGROUND_SYNC_SECONDS", "300").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 300


def _run_calendar_auto_sync_once() -> None:
    """Sync Google Calendar for all non-expired users in the users DB."""
    data_dir = _service_data_dir()
    try:
        from kairo.storage.user_store import _conn as _users_conn
        now = datetime.now(timezone.utc).isoformat()
        with _users_conn(data_dir) as db:
            rows = db.execute(
                "SELECT id FROM users WHERE is_demo = 0 "
                "OR demo_expires_at IS NULL OR demo_expires_at > ?",
                (now,),
            ).fetchall()
        user_ids = [r["id"] for r in rows]
    except Exception:
        return
    for uid in user_ids:
        try:
            CalendarService(uid, data_dir).sync_google_accounts_if_stale()
        except Exception:
            continue


def _calendar_auto_sync_loop() -> None:
    interval = _calendar_background_sync_seconds()
    while not _calendar_auto_sync_stop.is_set():
        _run_calendar_auto_sync_once()
        _calendar_auto_sync_stop.wait(interval)


# ── Models ────────────────────────────────────────────────────────────────────

class PMChatRequest(BaseModel):
    message: str
    session_id: str = "default"  # thread ID (chat conversation identifier)
    provider: str = Field(default_factory=lambda: _llm_defaults()[0])
    model: str = Field(default_factory=lambda: _llm_defaults()[1])
    base_url: Optional[str] = Field(default_factory=lambda: _llm_defaults()[3])
    api_key: Optional[str] = Field(default_factory=lambda: _llm_defaults()[2])


class PMChatResponse(BaseModel):
    session_id: str
    reply: str


class GoogleCalendarEventWriteRequest(BaseModel):
    title: str = "Scheduled block"
    date: str
    start: str
    end: str
    notes: str = ""
    location: str = ""


class GoogleCalendarEventPatchRequest(BaseModel):
    title: Optional[str] = None
    date: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    notes: Optional[str] = None
    location: Optional[str] = None


# ── Routes ────────────────────────────────────────────────────────────────────

@app.post("/personal-manager/chat", response_model=PMChatResponse)
def pm_chat(req: PMChatRequest, request: Request):
    user = require_user(request)
    refuse_if_off("chat")
    _rate_limit(request, user)
    _consume_credit_or_402(user)
    thread_id = normalize_pm_session_id(req.session_id)
    config = PMConfig(
        user_id=user.id,
        provider=req.provider, model=req.model, api_key=req.api_key,
        base_url=req.base_url, data_dir=_service_data_dir(), session_id=thread_id,
    )
    try:
        reply = run_pm(req.message, config)
    except Exception:
        _log.exception("pm_chat error for user %s", user.id)
        raise HTTPException(status_code=500, detail="An internal error occurred. Please try again.")
    return PMChatResponse(session_id=thread_id, reply=reply)


@app.post("/personal-manager/stream")
async def pm_stream(req: PMChatRequest, request: Request):
    user = require_user(request)
    refuse_if_off("chat")
    _rate_limit(request, user)
    _consume_credit_or_402(user)
    thread_id = normalize_pm_session_id(req.session_id)
    config = PMConfig(
        user_id=user.id,
        provider=req.provider, model=req.model, api_key=req.api_key,
        base_url=req.base_url, data_dir=_service_data_dir(), session_id=thread_id,
    )

    async def _event_stream():
        try:
            async for kind, value in astream_pm(req.message, config):
                payload = json.dumps({"type": kind, "data": value}, ensure_ascii=False)
                yield f"data: {payload}\n\n"
        except Exception:
            _log.exception("pm_stream error for user %s", user.id)
            ops_store.record_failed_turn("/personal-manager/stream")
            payload = json.dumps({"type": "error", "data": "An internal error occurred."}, ensure_ascii=False)
            yield f"data: {payload}\n\n"

    return StreamingResponse(_event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/orchestrator/stream")
async def orchestrator_stream(req: PMChatRequest, request: Request):
    user = require_user(request)
    refuse_if_off("chat")       # before a credit is spent
    _rate_limit(request, user)
    from kairo.agents.graph import astream_graph
    from kairo.agents.config import OrchestratorConfig
    from kairo.storage.user_store import ThreadOwnershipError, ensure_thread
    thread_id = normalize_pm_session_id(req.session_id)
    # Register the thread in users.db
    try:
        ensure_thread(_service_data_dir(), user.id, thread_id)
    except ThreadOwnershipError:
        raise HTTPException(status_code=404, detail="Session not found")

    # Pressing Approve or Reject on a card sends "approve <id>" or "reject <id>". That answers a
    # question Kairo asked: it is not a new request and no model reads it, so it costs no credit,
    # and a card can still be answered by someone who has none left.
    free = is_approval_command(req.message)

    # A message sent again with the same Idempotency-Key (the client's retry after a dropped
    # connection, a double submit) is carried out once: a retry follows the turn still running,
    # or gets the stored reply of the one that finished, and uses no credit.
    key = request.headers.get("Idempotency-Key", "").strip()
    if key:
        if not idempotency.valid_key(key):
            raise HTTPException(status_code=400, detail="Invalid Idempotency-Key.")
        claimed = idempotency.claim(_service_data_dir(), user.id, key,
                                    idempotency.fingerprint("orchestrator/stream", thread_id, req.message))
        if claimed.outcome == "mismatch":
            raise HTTPException(status_code=422, detail="This Idempotency-Key was already used for a different message.")
        if claimed.outcome == "running":
            run = turns.running(user.id, key)
            if run is not None:
                return _sse_response(run.follow())
            # Claimed, but not running here: the server restarted while it ran.
            idempotency.finish(_service_data_dir(), user.id, key, turns.INTERRUPTED_REPLY)
            return _sse_response(turns.replay(turns.INTERRUPTED_REPLY))
        if claimed.outcome == "done":
            return _sse_response(turns.replay(claimed.response or ""))
        try:
            if not free:
                _consume_credit_or_402(user)
        except HTTPException:
            idempotency.release(_service_data_dir(), user.id, key)
            raise
    elif not free:
        _consume_credit_or_402(user)
    env = load_default_llm_from_env()
    config = OrchestratorConfig(
        user_id=user.id,
        session_id=thread_id,
        data_dir=_service_data_dir(),
        provider=env.get("provider", req.provider),
        model=env.get("model", req.model),
        api_key=env.get("api_key") or req.api_key,
        base_url=env.get("base_url") or req.base_url,
        pm_provider=env.get("provider", req.provider),
        pm_model=os.environ.get("PM_MODEL") or env.get("model", req.model),   # unset or empty: the main model
        pm_api_key=env.get("api_key") or req.api_key,
        pm_base_url=env.get("base_url") or req.base_url,
    )

    async def _turn_events():
        """(stream line, reply text it adds) for each event of the turn."""
        try:
            async for kind, value in astream_graph(req.message, config):
                if kind == "progress":
                    yield turns.sse({"progress": value}), ""
                elif kind == "token":
                    yield turns.sse({"token": value}), value
                elif kind == "outcome":
                    yield turns.sse({"outcome": value}), ""
        except Exception:
            # The reply has started, so the request still answers 200; this is the turn's only trace as a failure.
            ops_store.record_failed_turn("/orchestrator/stream")
            raise

    if key:
        run = turns.start(user.id, key, _turn_events(),
                          lambda reply: idempotency.finish(_service_data_dir(), user.id, key, reply))
        return _sse_response(run.follow())

    async def _event_stream():
        try:
            async for line, _text in _turn_events():
                yield line
        except Exception:
            _log.exception("orchestrator_stream error for user %s", user.id)
            yield turns.sse({"type": "error", "data": "An internal error occurred."})
        yield turns.DONE

    return _sse_response(_event_stream())


def _sse_response(lines) -> StreamingResponse:
    return StreamingResponse(lines, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class ReportTurnRequest(BaseModel):
    session_id: str = Field(default="default", max_length=200)
    message: str = Field(default="", max_length=4000)      # what the user said
    reply: str = Field(default="", max_length=8000)         # the reply they are reporting; empty for feedback about no one reply
    note: str = Field(default="", max_length=1000)          # what was wrong, in their words

    @model_validator(mode="after")
    def _says_something(self) -> "ReportTurnRequest":
        if not self.reply.strip() and not self.note.strip():
            raise ValueError("a report names a reply, or says something in its note")
        return self


@app.post("/personal-manager/feedback", status_code=201)
def report_turn(body: ReportTurnRequest, request: Request) -> dict:
    """Send one reply to the Kairo team as wrong: the message, the reply and the user's note. With
    no reply it is feedback about nothing in particular, and the note is all of it.

    It is the user's choice each time, and the page says what is sent before they send it. The
    report is kept with the `session` value the thread's traces carry, so an admin can find the
    turn in LangSmith."""
    user = require_user(request)
    enforce_rate_limit(_service_data_dir(), [user_bucket(user.id, "feedback_user")],
                       [RateLimitRule(env_limit("FEEDBACK_RATE_LIMIT_HOURLY", 20), 3600, "feedback/hour")],
                       detail="Too many reports. Please try again later.")
    from kairo.agents.config import OrchestratorConfig
    thread_id = normalize_pm_session_id(body.session_id)
    trace_session = turn_metadata(OrchestratorConfig(session_id=thread_id, user_id=user.id)).get("session", "")
    entry = admin_store.add_feedback(_service_data_dir(), user.id, thread_id, body.message.strip(),
                                     body.reply.strip(), body.note.strip(), trace_session)
    return {"id": entry.id}


@app.get("/personal-manager/sessions")
def list_pm_sessions(request: Request) -> dict:
    user = require_user(request)
    from kairo.storage.user_store import list_threads
    threads = list_threads(_service_data_dir(), user.id)
    return {"sessions": [{"sessionId": t.id, "title": t.title, "lastActiveAt": t.last_active_at} for t in threads]}


@app.get("/personal-manager/sessions/{session_id}")
def get_pm_session(session_id: str, request: Request) -> dict:
    user = require_user(request)
    from kairo.storage.user_store import list_threads
    thread_id = normalize_pm_session_id(session_id)
    threads = list_threads(_service_data_dir(), user.id)
    match = next((t for t in threads if t.id == thread_id), None)
    if match is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"sessionId": match.id, "title": match.title, "lastActiveAt": match.last_active_at}


@app.get("/personal-manager/sessions/{session_id}/messages")
def get_pm_session_messages(session_id: str, request: Request) -> dict:
    user = require_user(request)
    from kairo.agents.personal_manager.agent import get_thread_messages
    from kairo.storage.user_store import list_threads
    thread_id = normalize_pm_session_id(session_id)
    threads = list_threads(_service_data_dir(), user.id)
    if not any(t.id == thread_id for t in threads):
        raise HTTPException(status_code=404, detail="Session not found")
    messages = get_thread_messages(user.id, thread_id, _service_data_dir())
    return {"messages": messages}


@app.delete("/personal-manager/sessions/{session_id}", status_code=204)
def delete_pm_session(session_id: str, request: Request):
    user = require_user(request)
    from kairo.storage.user_store import delete_thread
    from kairo.storage.control_store import delete_thread_data
    thread_id = normalize_pm_session_id(session_id)
    delete_thread(_service_data_dir(), user.id, thread_id)
    delete_thread_data(user.id, thread_id, _service_data_dir())


@app.get("/personal-manager/upcoming")
def get_pm_upcoming(request: Request, sessionId: str = "default", days: int = 1):
    user = require_user(request)
    events = get_upcoming_events(user.id, _service_data_dir(), days=max(1, min(days, 30)))
    return {"events": events}


@app.get("/personal-manager/tasks")
def get_pm_tasks(request: Request):
    """The user's open tasks, for the calendar's task list. Read-only: tasks are
    added, completed and removed through the agent, which asks before it deletes."""
    user = require_user(request)
    try:
        todos = _load_todos(user.id, _service_data_dir())
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"tasks": [{"id": item.id, "title": item.title, "due": item.due}
                      for item in todos.items if not item.done]}


@app.get("/personal-manager/memory")
def get_pm_memory(request: Request):
    """What Kairo remembers about the user, for the About me panel. Read-only: a fact is
    remembered by asking the agent, and private notes are counted, never returned."""
    user = require_user(request)
    from kairo.domains.memory import memory_overview
    from kairo.storage.control_store import pm_db_path
    data_dir = _service_data_dir()
    # Web chat keeps a user's profile in their own data directory (see astream_graph).
    return memory_overview(user.id, data_dir, os.path.dirname(pm_db_path(user.id, data_dir)))


class PetStateRequest(BaseModel):
    xp: int = 0
    energy: int = 72
    bond: int = 18
    focusStreak: int = 0


@app.get("/personal-manager/pet")
def get_pm_pet(request: Request) -> dict:
    user = require_user(request)
    from kairo.storage.control_store import get_pet_state
    return get_pet_state(user.id, _service_data_dir())


@app.put("/personal-manager/pet", status_code=204)
def save_pm_pet(body: PetStateRequest, request: Request) -> None:
    user = require_user(request)
    from kairo.storage.control_store import save_pet_state
    save_pet_state(user.id, _service_data_dir(), body.model_dump())


@app.get("/personal-manager/schedule/{session_id}")
def get_pm_schedule(session_id: str, request: Request):
    user = require_user(request)
    return _load_schedule(user.id, _service_data_dir()).model_dump()


@app.put("/personal-manager/schedule/{session_id}", status_code=200)
def put_pm_schedule(session_id: str, body: ScheduleData, request: Request):
    user = require_user(request)
    _save_schedule(body, user.id, _service_data_dir())
    return {"ok": True}


_GOOGLE_CONNECTED_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Google Calendar connected</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0;
background:#f7f8f7;color:#1c2421}}main{{text-align:center;padding:24px}}h1{{font-size:20px;margin:0 0 8px}}
p{{margin:0;color:#56615c}}</style></head>
<body><main><h1>Google Calendar connected</h1>
<p>{detail} You can close this tab and go back to Kairo.</p></main></body></html>"""


@app.get("/personal-manager/google-calendar/connect")
def connect_google_calendar(request: Request, sessionId: str = "default"):
    user = require_user(request)
    if user.is_demo:
        raise HTTPException(status_code=403, detail="Google Calendar is not available in demo accounts.")
    scopes = _google_calendar_scope().split()
    flow = _build_google_oauth_flow(scopes)
    authorization_url, _ = flow.authorization_url(
        access_type="offline", include_granted_scopes="true",
        prompt="consent", state=_sign_google_state(user.id),
    )
    return RedirectResponse(authorization_url)


@app.get("/personal-manager/google-calendar/callback")
def google_calendar_callback(request: Request) -> HTMLResponse:
    state = request.query_params.get("state", "")
    if not state:
        raise HTTPException(status_code=400, detail="Missing OAuth state")
    user_id = _verify_google_state(state)
    scopes = _google_calendar_scope().split()
    flow = _build_google_oauth_flow(scopes)
    try:
        flow.fetch_token(authorization_response=str(request.url))
    except Exception:
        _log.exception("Google OAuth token exchange failed for user %s", user_id)
        raise HTTPException(status_code=400, detail="OAuth token exchange failed. Please try connecting again.")
    credentials = flow.credentials
    try:
        account = upsert_calendar_account(
            user_id, _service_data_dir(), provider="google", account_email="",
            calendar_id=os.environ.get("GOOGLE_CALENDAR_ID", "primary").strip() or "primary",
            access_token=credentials.token or "",
            refresh_token=credentials.refresh_token or "",
            token_expiry=credentials.expiry.isoformat() if credentials.expiry else None,
            scopes=list(credentials.scopes or scopes),
        )
    except CalendarTokenKeyError:
        # Tokens are never stored unencrypted, so without a key there is nothing to connect.
        _log.error("Google Calendar connect refused: AUTH_ENCRYPTION_KEY is not configured")
        raise HTTPException(status_code=503, detail="Google Calendar is not available on this server yet.")
    try:
        results = CalendarService(user_id, _service_data_dir()).sync_google_accounts()
        synced = sum(r.synced for r in results)
        detail = f"{synced} event{'' if synced == 1 else 's'} synced."
    except Exception:
        # The account is saved; the background sync will try again.
        _log.exception("First Google Calendar sync failed for account %s", account.id)
        detail = "The first sync did not finish. Kairo will try again shortly."
    return HTMLResponse(_GOOGLE_CONNECTED_PAGE.format(detail=detail))


@app.get("/personal-manager/google-calendar/accounts")
def get_google_calendar_accounts(request: Request) -> dict:
    user = require_user(request)
    accounts = list_calendar_accounts(user.id, _service_data_dir(), provider="google")
    return {"accounts": [a.model_dump() for a in accounts]}


@app.post("/personal-manager/google-calendar/sync")
def sync_google_calendar(request: Request) -> dict:
    user = require_user(request)
    try:
        results = CalendarService(user.id, _service_data_dir()).sync_google_accounts()
    except Exception:
        _log.exception("Calendar sync failed for user %s", user.id)
        raise HTTPException(status_code=502, detail="Calendar sync failed. Please try again.")
    return {"ok": True, "sync": [_sync_result_response(r) for r in results]}


@app.post("/personal-manager/google-calendar/auto-sync")
def auto_sync_google_calendar(request: Request, staleSeconds: int = 60) -> dict:
    user = require_user(request)
    data_dir = _service_data_dir()
    results = CalendarService(user.id, data_dir).sync_google_accounts_if_stale(
        stale_after_seconds=max(0, min(staleSeconds, 3600))
    )
    accounts = list_calendar_accounts(user.id, data_dir, provider="google")
    return {"ok": True, "skipped": not results,
            "sync": [_sync_result_response(r) for r in results],
            "accounts": [a.model_dump() for a in accounts]}


@app.get("/personal-manager/google-calendar/events")
def get_google_calendar_events(request: Request, start: Optional[str] = None,
                                end: Optional[str] = None, limit: int = 200) -> dict:
    user = require_user(request)
    events = CalendarService(user.id, _service_data_dir()).list_events(
        start=_parse_calendar_date(start), end=_parse_calendar_date(end), limit=limit,
    )
    return {"events": [_calendar_event_response(e) for e in events]}


@app.post("/personal-manager/google-calendar/events")
def create_google_calendar_event(body: GoogleCalendarEventWriteRequest, request: Request) -> dict:
    user = require_user(request)
    try:
        event = CalendarService(user.id, _service_data_dir()).create_google_event_from_entry(body.model_dump())
    except CalendarWriteUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception:
        _log.exception("Calendar event create failed for user %s", user.id)
        raise HTTPException(status_code=502, detail="Failed to create calendar event. Please try again.")
    return {"event": _calendar_event_response_from_event(event)}


@app.patch("/personal-manager/google-calendar/events/{provider_event_id}")
def update_google_calendar_event(provider_event_id: str, body: GoogleCalendarEventPatchRequest,
                                  request: Request) -> dict:
    user = require_user(request)
    try:
        event = CalendarService(user.id, _service_data_dir()).update_google_event(
            provider_event_id, body.model_dump(exclude_none=True),
        )
    except CalendarWriteUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception:
        _log.exception("Calendar event update failed for user %s, event %s", user.id, provider_event_id)
        raise HTTPException(status_code=502, detail="Failed to update calendar event. Please try again.")
    return {"event": _calendar_event_response_from_event(event)}


@app.delete("/personal-manager/google-calendar/events/{provider_event_id}")
def delete_google_calendar_event(provider_event_id: str, request: Request) -> dict:
    user = require_user(request)
    try:
        CalendarService(user.id, _service_data_dir()).delete_google_event(provider_event_id)
    except Exception:
        _log.exception("Calendar event delete failed for user %s, event %s", user.id, provider_event_id)
        raise HTTPException(status_code=502, detail="Failed to delete calendar event. Please try again.")
    return {"ok": True}


@app.delete("/personal-manager/google-calendar/accounts/{account_id}")
def disconnect_google_calendar_account(account_id: str, request: Request) -> dict:
    user = require_user(request)
    disconnected = CalendarService(user.id, _service_data_dir()).disconnect_google_account(account_id)
    return {"ok": disconnected}


@app.get("/personal-manager/approvals")
def get_pm_approvals(request: Request) -> dict:
    user = require_user(request)
    data_dir = _service_data_dir()
    expire_due_approvals(user.id, data_dir)
    approvals = list_approval_requests(user.id, data_dir, limit=50)
    return {"approvals": [approval_response(a, data_dir) for a in approvals]}


@app.get("/personal-manager/approvals/{approval_id}")
def get_pm_approval_detail(approval_id: str, request: Request) -> dict:
    user = require_user(request)
    data_dir = _service_data_dir()
    expire_due_approvals(user.id, data_dir)
    approval = get_approval_request(user.id, data_dir, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    return approval_response(approval, data_dir, include_preview=True)


@app.post("/personal-manager/approvals/{approval_id}/approve")
def approve_pm_approval_route(approval_id: str, request: Request) -> dict:
    user = require_user(request)
    result = approve_pm_request(approval_id, _service_data_dir(), session_id=user.id)
    return {"ok": not result.lower().startswith(("error:", "no approval", "that request expired")), "reply": result}


@app.post("/personal-manager/approvals/{approval_id}/reject")
def reject_pm_approval_route(approval_id: str, request: Request) -> dict:
    user = require_user(request)
    result = reject_pm_request(approval_id, _service_data_dir(), session_id=user.id)
    return {"ok": not result.lower().startswith(("no approval", "that request expired")), "reply": result}


@app.get("/personal-manager/audit")
def get_pm_audit(request: Request, sessionId: str = "", limit: int = 50) -> dict:
    user = require_user(request)
    data_dir = _service_data_dir()
    if sessionId:
        thread_id = normalize_pm_session_id(sessionId)
        events = list_audit_events(thread_id, data_dir, user_id=user.id, limit=limit)
    else:
        events = list_all_audit_events(user.id, data_dir, limit=limit)
    return {"events": events}


@app.get("/personal-manager/decisions")
def get_pm_decisions(request: Request, sessionId: str = "", limit: int = 20) -> dict:
    user = require_user(request)
    data_dir = _service_data_dir()
    if sessionId:
        thread_id = normalize_pm_session_id(sessionId)
        decisions = list_turn_decisions(thread_id, data_dir, user_id=user.id, limit=limit)
    else:
        decisions = list_all_turn_decisions(user.id, data_dir, limit=limit)
    return {"decisions": decisions}
