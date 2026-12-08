"""Sentry is off without a DSN, and with one it is sent the error and nothing the user wrote."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from kairo.core.observability.errors import configure_error_tracking, error_tracking_options, without_the_address

API_ROOT = Path(__file__).resolve().parents[2]

# Runs in a process of its own: starting the SDK patches the web framework and logging for good.
# Its transport keeps what would be sent and sends nothing. Every secret is put together at run
# time, so finding one in an event means it was collected, not that its line of source was quoted.
_PROBE = r'''
import json, logging
import sentry_sdk
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sentry_sdk.integrations.logging import ignore_logger_for_events
from sentry_sdk.transport import Transport
from kairo.core.observability.errors import error_tracking_options

sent = []

class Keep(Transport):
    def capture_envelope(self, envelope):
        sent.extend([item.type, item.payload.json] for item in envelope.items)

def secret(kind):
    return "-".join([kind, "SEC" + "RET"])

sentry_sdk.init(**error_tracking_options({"SENTRY_DSN": "https://public@o0.ingest.sentry.invalid/1"}), transport=Keep)
ignore_logger_for_events("kairo.agent")
app = FastAPI()

@app.post("/sessions/{session_id}")
async def crash(session_id: str, request: Request):
    note = secret("LOCAL") + (await request.json())["message"]
    logging.getLogger("kairo.api.app").info(secret("EARLIER-LOG") + note)
    raise RuntimeError("the store is locked")

@app.post("/turn")
async def turn(request: Request):
    try:
        raise ValueError("the turn failed")
    except Exception:
        logging.getLogger("kairo.api.app").exception("turn failed for user %s", "user-123")
        logging.getLogger("kairo.agent").error(secret("AGENT-LOG"))
    return {}

client = TestClient(app, raise_server_exceptions=False)
client.post("/sessions/" + secret("PATH") + "?sessionId=" + secret("QUERY"), json={"message": secret("BODY")},
            headers={"Cookie": "kairo_session=" + secret("COOKIE"), "X-Note": secret("HEADER")})
client.post("/turn", json={"message": secret("BODY")})
sentry_sdk.flush()
print(json.dumps(sent, default=str))
'''


def test_nothing_is_started_without_a_dsn(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert error_tracking_options({}) is None and error_tracking_options({"SENTRY_DSN": "  "}) is None
    assert configure_error_tracking() is False


def test_the_options_collect_nothing_personal_and_hook_no_model_client():
    options = error_tracking_options({"SENTRY_DSN": "https://public@o0.ingest.sentry.invalid/1", "SENTRY_ENVIRONMENT": "staging"})
    collected = options["data_collection"]
    assert options["environment"] == "staging" and options["max_breadcrumbs"] == 0
    assert options["auto_enabling_integrations"] is False and options["auto_session_tracking"] is False
    assert collected["http_bodies"] == [] and collected["stack_frame_variables"] is False and collected["user_info"] is False
    assert collected["gen_ai"] == {"inputs": False, "outputs": False}
    assert sorted(type(i).__name__ for i in options["integrations"]) == ["FastApiIntegration", "LoggingIntegration",
                                                                         "StarletteIntegration"]


def test_the_address_is_dropped_from_an_event():
    event = {"request": {"method": "GET", "url": "https://api.example/personal-manager/sessions/my-diary", "headers": {}}}
    assert without_the_address(event, {}) == {"request": {"method": "GET"}}
    assert without_the_address({"level": "error"}, {}) == {"level": "error"}


def test_an_error_is_sent_without_anything_the_user_wrote():
    result = subprocess.run([sys.executable, "-c", _PROBE], cwd=API_ROOT, capture_output=True, text=True, timeout=120,
                            env={"PATH": "/usr/bin:/bin", "SENTRY_AGENT_HINTS": "0"})
    assert result.returncode == 0, result.stderr
    sent = json.loads(result.stdout.strip().splitlines()[-1])
    events = [payload for kind, payload in sent if kind == "event"]

    assert [kind for kind, _payload in sent] == ["event", "event"]            # the two errors, and no logs or sessions
    assert [event["transaction"] for event in events] == ["/sessions/{session_id}", "/turn"]
    assert events[0]["exception"]["values"][-1]["value"] == "the store is locked"
    assert events[1]["logentry"]["message"] == "turn failed for user %s"
    assert events[0]["request"] == {"method": "POST"} and events[0]["breadcrumbs"]["values"] == []
    assert "SECRET" not in json.dumps(sent)                                   # body, path, query, cookie, header, local, logs
