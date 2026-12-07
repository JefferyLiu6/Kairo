"""Simulated users: the client speaks the web app's protocol, sessions keep to their budget, and the log holds intents."""
import json
import random
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from evals.sim.archetypes import ARCHETYPES, archetype_for
from evals.sim.client import KairoClient, cards_in
from evals.sim.models import Action, Commitment, Diary, GoalResult, Life, SessionPlan, Surprise
from evals.sim.report import render, summarize
from evals.sim.run import DAILY_MESSAGES, Run, RunError, init_run, run_sessions
from evals.sim.transcripts import lives_of, render_transcripts

TZ = "America/Toronto"
NOW = datetime(2026, 12, 7, 9, 30, tzinfo=ZoneInfo(TZ))
CARD_REPLY = ("I can move it.\nApproval required [abc123]: Move standup to 10:00\nRisk: medium.\n"
              "Reply `approve abc123` to go ahead, or `reject abc123` to cancel.")


def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode() + b"data: [DONE]\n\n"


class FakeKairo:
    """The parts of the API the simulator calls. A message containing 'move' gets an approval card."""

    def __init__(self, credits: int = 100) -> None:
        self.sent: list[dict] = []
        self.credits = credits
        self.pending = [{"id": "old999", "summary": "Delete gym", "riskLevel": "high", "status": "pending"},
                        {"id": "done111", "summary": "x", "riskLevel": "low", "status": "executed"}]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/auth/csrf":
            assert request.headers["cookie"] == "kairo_session=tok-1"
            return httpx.Response(200, json={"csrf_token": "csrf-1"})
        if path == "/orchestrator/stream":
            assert request.headers["X-CSRF-Token"] == "csrf-1"
            assert request.headers["Idempotency-Key"]
            assert request.headers["X-Timezone"] == TZ
            body = json.loads(request.content)
            self.sent.append(body)
            if self.credits <= 0:
                return httpx.Response(402, json={"detail": "No credits left today"})
            self.credits -= 1
            if "move" in body["message"]:
                return httpx.Response(200, content=sse({"progress": "thinking"}, {"token": CARD_REPLY}))
            return httpx.Response(200, content=sse({"token": "Done: "}, {"token": body["message"]},
                                                   {"outcome": "acted"}))
        if path == "/personal-manager/upcoming":
            return httpx.Response(200, json={"events": [{"title": "Standup", "date": "2026-12-07", "start": "09:30",
                                                         "end": "09:45", "notes": "private"}]})
        if path == "/personal-manager/tasks":
            return httpx.Response(200, json={"tasks": [{"id": "t1", "title": "Taxes", "due": None}]})
        if path == "/personal-manager/approvals":
            return httpx.Response(200, json={"approvals": self.pending})
        return httpx.Response(404)


def fake_client(kairo: FakeKairo, token: str = "tok-1") -> KairoClient:
    http = httpx.Client(base_url="https://kairo.test", transport=httpx.MockTransport(kairo))
    return KairoClient("https://kairo.test", token, TZ, http=http)


# ── Client ────────────────────────────────────────────────────────────────────

def test_cards_are_read_from_a_reply_the_way_the_web_app_reads_them():
    assert [c.model_dump() for c in cards_in(CARD_REPLY)] == [
        {"id": "abc123", "summary": "Move standup to 10:00", "risk": "medium"}]
    assert cards_in("Added 'taxes'.") == []


def test_say_streams_the_reply_and_its_outcome():
    kairo = FakeKairo()
    client = fake_client(kairo)

    reply = client.say("add taxes", "thread-1")

    assert (reply.text, reply.outcome, reply.status, reply.error) == ("Done: add taxes", "acted", 200, None)
    assert kairo.sent == [{"message": "add taxes", "session_id": "thread-1"}]
    assert client.say("move standup", "thread-1").cards[0].id == "abc123"


def test_say_reports_running_out_of_credits():
    reply = fake_client(FakeKairo(credits=0)).say("add taxes", "t")
    assert reply.out_of_credits and reply.error == "402: No credits left today"


def test_view_shows_the_panels_and_only_pending_cards():
    view = fake_client(FakeKairo()).view()
    assert view.upcoming == [{"title": "Standup", "date": "2026-12-07", "start": "09:30", "end": "09:45"}]
    assert view.tasks == [{"title": "Taxes", "due": None}]
    assert [c.id for c in view.pending] == ["old999"]


def test_the_client_signs_in_and_reads_the_real_app_with_a_sim_account(tmp_path, monkeypatch):
    from kairo.api import sim_accounts
    from kairo.api.app import app

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GOOGLE_CALENDAR_BACKGROUND_SYNC_SECONDS", "0")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    [account] = sim_accounts.create_sim_accounts(str(tmp_path), 1)
    with TestClient(app) as http:
        client = KairoClient("http://testserver", account["session_token"], TZ, http=http)
        view = client.view()
        assert view.error is None and view.pending == []
        assert client.csrf()  # the token the stream sends with each message


# ── Runs and sessions ─────────────────────────────────────────────────────────

def life(name: str = "Ana") -> Life:
    return Life(
        first_name=name, situation="Nurse on rotating shifts.", texting_style="short, lowercase",
        commitments=[Commitment(weekday="Mon", time="09:30", what="standup", recurring=True)] * 3,
        todos=["taxes", "call mom"], surprises=[Surprise(day=1, what="shift swap"), Surprise(day=5, what="sick kid")],
        hopes="fewer dropped balls",
    )


class ScriptedBrain:
    """Plays a user with a fixed script of actions; then leaves."""

    def __init__(self, script: list[Action]) -> None:
        self.script = list(script)
        self.contexts: list[str] = []

    def life(self, archetype, seed, start_weekday):
        return life()

    def plan(self, context):
        self.contexts.append(context)
        return SessionPlan(mood="rushed", goals=["move standup"])

    def act(self, context):
        self.contexts.append(context)
        return self.script.pop(0) if self.script else Action(kind="leave", intent="done")

    def diary(self, context):
        return Diary(summary="It asked before moving my standup.",
                     goals=[GoalResult(goal="move standup", outcome="done")],
                     friction=["had to approve a card"], trust=4, would_return=4, quote="handy")


@pytest.fixture
def accounts(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text("\n".join(json.dumps({"email": f"sim-0{i}@sim.invalid", "user_id": f"u{i}",
                                          "session_token": f"tok-{i}"}) for i in (1, 2, 3)))
    return path


def new_run(tmp_path, accounts, brain, count=1) -> Run:
    run = Run("week1", root=tmp_path / "runs")
    init_run(run, accounts_path=str(accounts), base_url="https://kairo.test", model="fake:model",
             timezone=TZ, brain=brain, count=count, today=date(2026, 12, 7))
    return run


def test_init_gives_users_archetypes_in_turn_and_keeps_tokens_out_of_the_run(tmp_path, accounts):
    run = new_run(tmp_path, accounts, ScriptedBrain([]), count=3)

    assert [(u.id, u.archetype.key) for u in run.users()] == [
        ("sim-01", archetype_for(0).key), ("sim-02", archetype_for(1).key), ("sim-03", archetype_for(2).key)]
    for path in run.dir.rglob("*.json"):
        assert "tok-" not in path.read_text()
    with pytest.raises(RunError, match="already exists"):
        new_run(tmp_path, accounts, ScriptedBrain([]))


def test_a_session_logs_intents_replies_approvals_and_the_diary(tmp_path, accounts):
    kairo = FakeKairo()
    brain = ScriptedBrain([
        Action(kind="check", intent="see today"),
        Action(kind="say", text="move standup to 10", intent="standup Monday 10:00", expects="a card"),
        Action(kind="approve", approval_id="zzz", intent="press approve on a card that is not there"),
        Action(kind="approve", approval_id="abc123", intent="approve the move", expects="moved"),
    ])
    run = new_run(tmp_path, accounts, brain)

    played = run_sessions(run, brain, chance=1.0, client_for=lambda token: fake_client(kairo, token), now=NOW)

    assert played == ["sim-01"]
    assert [m["message"] for m in kairo.sent] == ["move standup to 10", "approve abc123"]
    events = list(run.read())
    assert [e["type"] for e in events] == [
        "session_start", "look", "plan", "action", "look", "action", "reply", "action", "action", "reply",
        "action", "look", "diary", "session_end"]
    replies = [e for e in events if e["type"] == "reply"]
    assert replies[0]["intent"] == "standup Monday 10:00" and replies[0]["cards"][0]["id"] == "abc123"
    assert replies[1]["kind"] == "approve"
    assert all(e["day"] == 1 and e["date"] == "2026-12-07" for e in events)
    assert "sick kid" not in brain.contexts[0]  # a later day's surprise is not known yet
    assert "shift swap" in brain.contexts[0]


def test_sessions_keep_to_the_daily_message_budget(tmp_path, accounts):
    kairo = FakeKairo()
    chatty = [Action(kind="say", text=f"add task {i}", intent=f"task {i}") for i in range(50)]
    brain = ScriptedBrain(chatty)
    run = new_run(tmp_path, accounts, brain)
    per_session = ARCHETYPES[run.users()[0].archetype.key].max_messages

    for _ in range(5):
        run_sessions(run, brain, chance=1.0, client_for=lambda token: fake_client(kairo, token), now=NOW)

    assert len(kairo.sent) == DAILY_MESSAGES
    assert max(e["messages"] for e in run.read() if e["type"] == "session_end") == per_session


def test_users_drop_in_by_chance(tmp_path, accounts):
    brain = ScriptedBrain([])
    run = new_run(tmp_path, accounts, brain, count=3)
    kairo = FakeKairo()

    assert run_sessions(run, brain, chance=0.0, client_for=lambda t: fake_client(kairo, t), now=NOW) == []
    played = run_sessions(run, brain, chance=0.5, rng=random.Random(1),
                          client_for=lambda t: fake_client(kairo, t), now=NOW)
    assert 0 < len(played) < 3


def test_a_failing_model_call_ends_the_session_not_the_run(tmp_path, accounts):
    class Broken(ScriptedBrain):
        def plan(self, context):
            raise TimeoutError("model timed out")

    brain = Broken([])
    run = new_run(tmp_path, accounts, brain, count=2)
    kairo = FakeKairo()

    assert run_sessions(run, brain, chance=1.0, client_for=lambda t: fake_client(kairo, t), now=NOW) == [
        "sim-01", "sim-02"]
    errors = [e for e in run.read() if e["type"] == "sim_error"]
    assert len(errors) == 2 and "model timed out" in errors[0]["error"]
    assert "Sessions the simulator itself broke off: 2" in render(summarize(run.read()))


def test_the_report_counts_by_archetype_and_quotes_friction(tmp_path, accounts):
    kairo = FakeKairo()
    brain = ScriptedBrain([Action(kind="say", text="move standup", intent="move it"),
                           Action(kind="approve", approval_id="abc123", intent="ok")])
    run = new_run(tmp_path, accounts, brain)
    run_sessions(run, brain, chance=1.0, client_for=lambda t: fake_client(kairo, t), now=NOW)

    summary = summarize(run.read())
    row = summary["by_archetype"][archetype_for(0).key]
    assert (row["sessions"], row["messages"], row["cards_shown"], row["approved"], row["goals_done"]) == (1, 2, 1, 1, 1)
    text = render(summary)
    assert "had to approve a card" in text and archetype_for(0).name in text


def test_transcripts_show_each_session_with_intents_cards_and_diary_and_escape_what_was_said(tmp_path, accounts):
    kairo = FakeKairo()
    brain = ScriptedBrain([Action(kind="say", text="move <b>standup</b>", intent="move it to 10", expects="a card"),
                           Action(kind="approve", approval_id="abc123", intent="ok")])
    run = new_run(tmp_path, accounts, brain)
    run_sessions(run, brain, chance=1.0, client_for=lambda t: fake_client(kairo, t), now=NOW)
    run_sessions(run, brain, chance=1.0, client_for=lambda t: fake_client(kairo, t), now=NOW)

    page = render_transcripts(run.read(), "week1", lives_of(run.users()))

    assert page.count("<details class='session'>") == 2
    assert "move &lt;b&gt;standup&lt;/b&gt;" in page and "<b>standup</b>" not in page
    assert "move it to 10" in page and "Approval card [abc123]" in page and "pressed Approve" in page
    assert "had to approve a card" in page and "Ana: Nurse on rotating shifts." in page
