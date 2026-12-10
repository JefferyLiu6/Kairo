"""What an admin can do from the operations pages, who counts as one, and the record kept of it."""
from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

import kairo.agents.graph as graph_module
from kairo.api import account_data
from kairo.api.app import app
from kairo.api.auth import ADMIN_NEEDS_MFA, AcceptInviteRequest
from kairo.core.observability.tracing import turn_metadata
from kairo.agents.config import OrchestratorConfig
from kairo.storage import admin_store, identity
from kairo.storage.store import pm_dir
from kairo.storage.user_store import ensure_thread, get_user_by_email, init_users_db

PASSWORD = "long-test-passphrase"
ADMIN = "admin@example.com"
PERSON = "person@example.com"


@pytest.fixture
def client(tmp_path, monkeypatch, account_mail):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GOOGLE_CALENDAR_BACKGROUND_SYNC_SECONDS", "0")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("ADMIN_EMAILS", ADMIN)
    init_users_db(str(tmp_path))
    with TestClient(app) as c:
        c.data_dir = str(tmp_path)
        c.mail = account_mail
        yield c


def account(client, email: str):
    """A verified account, not signed in."""
    assert client.post("/auth/signup", json={
        "email": email, "password": PASSWORD, "display_name": "Someone"}).status_code == 200
    link = [body for to, subject, body in client.mail if to == email and subject.startswith("Verify")][-1]
    token = re.search(r"#token=([A-Za-z0-9_-]+)", link)[1]
    assert client.post("/auth/verification/confirm", json={"token": token, "password": PASSWORD}).status_code == 200
    return get_user_by_email(client.data_dir, email)


def sign_in(client, email: str, code: str = ""):
    return client.post("/auth/login", json={"email": email, "password": PASSWORD, "code": code})


def post(client, path: str, body: dict | None = None):
    csrf = client.get("/auth/csrf").json()["csrf_token"]
    return client.post(path, json=body or {}, headers={"X-CSRF-Token": csrf})


def admin(client) -> list[str]:
    """Sign in as an admin with two-step sign-in on. Returns its recovery codes, each good once."""
    account(client, ADMIN)
    assert sign_in(client, ADMIN).status_code == 200
    setup = post(client, "/auth/mfa/setup", {"password": PASSWORD}).json()
    enabled = post(client, "/auth/mfa/enable", {"password": PASSWORD,
                                                "code": identity.totp(setup["secret"], int(time.time()) // 30)})
    assert enabled.status_code == 200, enabled.text
    return enabled.json()["recovery_codes"]


def log(client) -> list[dict]:
    return client.get("/ops/log").json()["log"]


def found(client, email: str) -> dict | None:
    return post(client, "/ops/accounts/find", {"email": email}).json()["account"]


# ── Who is an admin ───────────────────────────────────────────────────────────

def test_the_operations_pages_need_a_listed_account_with_two_step_sign_in(client):
    assert client.get("/ops/stats").status_code == 401                 # not signed in

    account(client, PERSON)
    sign_in(client, PERSON)
    for path in ("/ops/stats", "/ops/switches", "/ops/feedback", "/ops/log"):
        refused = client.get(path)
        assert (refused.status_code, refused.json()["detail"]) == (403, "Admin access required")
    for path, body in (("/ops/accounts/find", {"email": ADMIN}), ("/ops/switches/chat", {"off": True}),
                       ("/ops/accounts/x/disable", {}), ("/ops/accounts/x/delete", {"email": ADMIN, "password": "p"}),
                       ("/ops/feedback/x/resolve", {})):
        assert post(client, path, body).status_code == 403

    account(client, ADMIN)
    sign_in(client, ADMIN)                                              # listed, but a password is all it has
    refused = client.get("/ops/stats")
    assert (refused.status_code, refused.json()["detail"]) == (403, ADMIN_NEEDS_MFA)
    assert client.get("/auth/me").json()["is_admin"] is True           # so the page can say what to do


def test_an_admin_with_two_step_sign_in_reads_the_figures(client):
    admin(client)
    response = client.get("/ops/stats?days=3")
    assert response.status_code == 200
    body = response.json()
    assert [day["turns"] for day in body["days"]] == [0, 0, 0] and body["alerts"] == [] and body["prices_set"] is False
    assert body["off"] == [] and body["open_reports"] == 0
    assert client.get("/ops/stats?days=400").status_code == 422


def test_every_admin_action_is_written_down_without_the_email_of_who_it_was_about(client):
    person = account(client, PERSON)
    admin(client)
    client.get("/ops/stats?days=7")
    found(client, PERSON)
    found(client, "nobody@example.com")
    post(client, f"/ops/accounts/{person.id}/disable")
    post(client, "/ops/switches/demo", {"off": True})

    entries = log(client)                                               # newest first
    assert [(e["action"], e["target"]) for e in entries] == [
        ("switch.off", "demo"), ("account.disable", person.id), ("account.lookup", ""),
        ("account.lookup", person.id), ("stats.view", "")]
    assert {e["admin_email"] for e in entries} == {ADMIN}
    assert PERSON not in json.dumps(entries) and "nobody@example.com" not in json.dumps(entries)


# ── Accounts ──────────────────────────────────────────────────────────────────

def test_an_account_is_found_by_its_exact_email_and_shows_how_it_stands(client):
    person = account(client, PERSON)
    ensure_thread(client.data_dir, person.id, "pm-a-thread")
    admin(client)

    assert found(client, "person@example") is None and found(client, "erson@example.com") is None
    record = found(client, " Person@Example.com ")
    assert (record["id"], record["email"], record["display_name"]) == (person.id, PERSON, "Someone")
    assert (record["email_verified"], record["mfa_enabled"], record["is_admin"], record["is_demo"]) == (True, False, False, False)
    assert (record["disabled_at"], record["threads"], record["last_seen_at"]) == (None, 1, None)
    assert set(record) == {"id", "email", "display_name", "created_at", "is_demo", "disabled_at", "credits_remaining",
                           "last_seen_at", "threads", "is_beta", "email_verified", "mfa_enabled", "is_admin"}


def test_a_disabled_account_is_signed_out_and_cannot_sign_in_until_it_is_enabled(client):
    person = account(client, PERSON)
    with TestClient(app) as theirs:
        assert sign_in(theirs, PERSON).status_code == 200 and theirs.get("/auth/me").status_code == 200
        admin(client)

        disabled = post(client, f"/ops/accounts/{person.id}/disable")
        assert disabled.status_code == 200 and disabled.json()["account"]["disabled_at"]
        assert theirs.get("/auth/me").status_code == 401                # signed out at once
        refused = sign_in(theirs, PERSON)
        assert refused.status_code == 401 and "disabled" in refused.json()["detail"]
        assert os.path.isdir(client.data_dir)                           # nothing it stored was touched
        assert any(to == PERSON and "disabled by the Kairo team" in body for to, _subject, body in client.mail)

        enabled = post(client, f"/ops/accounts/{person.id}/enable")
        assert enabled.json()["account"]["disabled_at"] is None
        assert sign_in(theirs, PERSON).status_code == 200


def test_an_admin_account_cannot_be_disabled_or_deleted_from_the_pages(client):
    codes = admin(client)
    me = get_user_by_email(client.data_dir, ADMIN)
    assert post(client, f"/ops/accounts/{me.id}/disable").status_code == 400
    refused = post(client, f"/ops/accounts/{me.id}/delete", {"email": ADMIN, "password": PASSWORD, "code": codes[0]})
    assert refused.status_code == 400 and "ADMIN_EMAILS" in refused.json()["detail"]
    assert post(client, "/ops/accounts/nobody/disable").status_code == 404
    assert client.get("/auth/me").status_code == 200


def test_deleting_an_account_takes_its_email_typed_again_and_the_admins_own_password_and_code(client):
    person = account(client, PERSON)
    ensure_thread(client.data_dir, person.id, "pm-a-thread")
    os.makedirs(pm_dir(person.id, client.data_dir), exist_ok=True)
    admin_store.add_feedback(client.data_dir, person.id, "pm-a-thread", "add milk", "Done.", "it was not", "hash")
    codes = admin(client)
    path = f"/ops/accounts/{person.id}/delete"

    def refused(**changed) -> str:
        response = post(client, path, {"email": PERSON, "password": PASSWORD, "code": codes[0], **changed})
        assert response.status_code == 400, response.text
        return response.json()["detail"]

    assert "does not match" in refused(email="other@example.com")
    assert "password" in refused(password="not-the-password")
    assert "code" in refused(code="")
    assert found(client, PERSON) is not None                            # still there after three refusals

    deleted = post(client, path, {"email": PERSON, "password": PASSWORD, "code": codes[1]})
    assert deleted.status_code == 200, deleted.text
    assert found(client, PERSON) is None and get_user_by_email(client.data_dir, PERSON) is None
    assert not os.path.exists(pm_dir(person.id, client.data_dir))
    assert admin_store.feedback_from(client.data_dir, person.id) == []
    assert any(to == PERSON and "deleted by the Kairo team" in body for to, _subject, body in client.mail)
    assert log(client)[1]["action"] == "account.delete"                 # under the look-up that followed it


# ── Emergency switches ────────────────────────────────────────────────────────

def test_a_switch_turns_sign_ups_and_the_demo_off_and_back_on(client):
    admin(client)
    assert [(s["name"], s["off"], s["changed_by"]) for s in client.get("/ops/switches").json()["switches"]] == [
        ("signups", False, None), ("demo", False, None), ("chat", False, None), ("reminders", False, None)]
    assert post(client, "/ops/switches/everything", {"off": True}).status_code == 404

    for name in ("signups", "demo"):
        changed = post(client, f"/ops/switches/{name}", {"off": True}).json()
        assert (changed["off"], changed["changed_by"]) == (True, ADMIN)
    assert client.get("/ops/stats").json()["off"] == ["signups", "demo"]

    with TestClient(app) as visitor:
        signup = visitor.post("/auth/signup", json={"email": "new@example.com", "password": PASSWORD, "display_name": "New"})
        assert signup.status_code == 503 and "not taking new accounts" in signup.json()["detail"]
        assert get_user_by_email(client.data_dir, "new@example.com") is None
        assert visitor.post("/auth/demo", json={}).status_code == 503

        post(client, "/ops/switches/signups", {"off": False})
        assert visitor.post("/auth/signup", json={
            "email": "new@example.com", "password": PASSWORD, "display_name": "New"}).status_code == 200


def test_pausing_chat_refuses_a_message_before_it_costs_a_credit(client, monkeypatch):
    async def graph(message, _config):
        yield ("token", "ok")

    monkeypatch.setattr(graph_module, "astream_graph", graph)
    admin(client)
    credits = client.get("/auth/me").json()["credits_remaining"]
    post(client, "/ops/switches/chat", {"off": True})

    for path in ("/orchestrator/stream", "/personal-manager/stream", "/personal-manager/chat"):
        paused = post(client, path, {"message": "add milk", "session_id": "s"})
        assert paused.status_code == 503 and "paused for maintenance" in paused.json()["detail"]
    assert client.get("/auth/me").json()["credits_remaining"] == credits

    post(client, "/ops/switches/chat", {"off": False})
    assert post(client, "/orchestrator/stream", {"message": "add milk", "session_id": "s"}).status_code == 200
    assert client.get("/auth/me").json()["credits_remaining"] == credits - 1


# ── Turns reported as wrong ───────────────────────────────────────────────────

def report(client, **changed):
    return post(client, "/personal-manager/feedback", {
        "session_id": "s", "message": "delete the midnight one", "reply": "Removed the 8 AM one.",
        "note": "wrong event", **changed})


def test_a_reported_turn_reaches_the_admin_with_the_value_its_traces_carry(client):
    person = account(client, PERSON)
    sign_in(client, PERSON)
    sent = report(client)
    assert sent.status_code == 201 and set(sent.json()) == {"id"}
    assert report(client, reply="", note="").status_code == 422         # it has to name a reply or say something
    assert client.get("/ops/feedback").status_code == 403               # the queue is not theirs to read

    admin(client)
    queue = client.get("/ops/feedback").json()
    (entry,) = queue["feedback"]
    assert (entry["message"], entry["reply"], entry["note"]) == ("delete the midnight one", "Removed the 8 AM one.", "wrong event")
    assert entry["user_id"] == person.id and "email" not in entry and PERSON not in json.dumps(queue)
    assert entry["trace_session"] == turn_metadata(OrchestratorConfig(session_id=entry["session_id"], user_id=person.id))["session"]
    assert client.get("/ops/stats").json()["open_reports"] == 1

    assert post(client, f"/ops/feedback/{entry['id']}/resolve").status_code == 200
    assert post(client, f"/ops/feedback/{entry['id']}/resolve").status_code == 404
    assert client.get("/ops/feedback").json()["feedback"] == []
    (resolved,) = client.get("/ops/feedback?resolved=true").json()["feedback"]
    assert resolved["resolved_by"] == ADMIN and client.get("/ops/stats").json()["open_reports"] == 0


def test_feedback_about_no_one_reply_reaches_the_admin_as_the_note_alone(client):
    person = account(client, PERSON)
    sign_in(client, PERSON)
    assert report(client, message="", reply="", note="the calendar is hard to read on my phone").status_code == 201

    admin(client)
    (entry,) = client.get("/ops/feedback").json()["feedback"]
    assert (entry["message"], entry["reply"], entry["note"], entry["user_id"]) == (
        "", "", "the calendar is hard to read on my phone", person.id)


def test_what_a_user_reported_is_in_their_export_and_is_limited_per_hour(client, monkeypatch):
    person = account(client, PERSON)
    sign_in(client, PERSON)
    monkeypatch.setenv("FEEDBACK_RATE_LIMIT_HOURLY", "1")
    assert report(client).status_code == 201
    assert report(client).status_code == 429

    with zipfile.ZipFile(io.BytesIO(account_data.export_account(client.data_dir, person))) as archive:
        (mine,) = json.loads(archive.read("reported.json"))
    assert (mine["message"], mine["note"]) == ("delete the midnight one", "wrong event")
    assert "user_id" not in mine and "resolved_by" not in mine


def test_reports_older_than_the_retention_are_deleted_when_a_new_one_arrives(tmp_path):
    import time_machine
    from datetime import datetime, timedelta, timezone

    start = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)
    with time_machine.travel(start, tick=False):
        admin_store.add_feedback(str(tmp_path), "u1", "s", "old", "reply", "", "hash")
    with time_machine.travel(start + timedelta(days=admin_store.FEEDBACK_RETENTION_DAYS + 1), tick=False):
        admin_store.add_feedback(str(tmp_path), "u1", "s", "new", "reply", "", "hash")
    assert [entry.message for entry in admin_store.list_feedback(str(tmp_path))] == ["new"]


# ── Beta testers and invitations ──────────────────────────────────────────────

NEW = "newcomer@example.com"
AcceptFields = set(AcceptInviteRequest.model_fields)


def invited(client, email: str = NEW) -> dict:
    sent = post(client, "/ops/invites", {"email": email})
    assert sent.status_code == 200, sent.text
    return sent.json()


def token_of(link: str) -> str:
    return re.search(r"/invite#token=([A-Za-z0-9_-]+)$", link)[1]


def accept(visitor, token: str, **changed):
    return visitor.post("/auth/invite/accept", json={"token": token, "display_name": "Newcomer", "password": PASSWORD,
                                                     **changed})


def test_an_invitation_is_emailed_and_makes_a_verified_beta_tester_who_is_signed_in(client):
    admin(client)
    made = invited(client, " Newcomer@Example.com ")
    assert (made["status"], made["emailed"], made["invite"]["email"], made["invite"]["created_by"]) == ("invited", True, NEW, ADMIN)
    (to, subject, body), = [mail for mail in client.mail if mail[1] == "You're invited to try Kairo"]
    assert to == NEW and made["link"] in body and "recorded in full" in body
    assert [one["email"] for one in client.get("/ops/invites").json()["invites"]] == [NEW]

    with TestClient(app) as visitor:
        assert visitor.post("/auth/invite/look", json={"token": token_of(made["link"])}).json() == {"email": NEW}
        joined = accept(visitor, token_of(made["link"]))
        assert joined.status_code == 200, joined.text
        me = visitor.get("/auth/me").json()                         # signed in, with no verification email in between
        assert (me["email"], me["display_name"], me["is_beta"], me["credits_remaining"]) == (NEW, "Newcomer", True, 100)
        assert not [mail for mail in client.mail if mail[0] == NEW and mail[1].startswith("Verify")]

        visitor.post("/auth/logout", headers={"X-CSRF-Token": visitor.get("/auth/csrf").json()["csrf_token"]})
        assert sign_in(visitor, NEW).status_code == 200             # the password they chose signs them in again
    assert client.get("/ops/invites").json()["invites"] == []       # used up
    record = found(client, NEW)
    assert (record["is_beta"], record["email_verified"]) == (True, True)


def test_an_invitation_works_once_and_only_for_the_address_it_names(client):
    admin(client)
    token = token_of(invited(client)["link"])
    with TestClient(app) as visitor:
        refused = accept(visitor, token, password="short")
        assert refused.status_code == 422                           # and the invitation is still good
        assert "email" not in AcceptFields                          # the visitor cannot choose the address
        assert accept(visitor, token, email="someone-else@example.com").status_code == 200
        assert visitor.get("/auth/me").json()["email"] == NEW
    with TestClient(app) as second:
        for path in ("/auth/invite/look", "/auth/invite/accept"):
            again = second.post(path, json={"token": token, "display_name": "Again", "password": PASSWORD})
            assert again.status_code == 400 and "no longer valid" in again.json()["detail"]
        assert second.post("/auth/invite/look", json={"token": "x" * 43}).status_code == 400


def test_an_invitation_can_be_withdrawn_or_replaced_and_expires(client, monkeypatch):
    import time_machine
    from datetime import datetime, timedelta, timezone

    admin(client)
    first = invited(client)
    second = invited(client)                                        # the same address again: the first link dies
    assert len(client.get("/ops/invites").json()["invites"]) == 1
    with TestClient(app) as visitor:
        assert visitor.post("/auth/invite/look", json={"token": token_of(first["link"])}).status_code == 400
        assert visitor.post("/auth/invite/look", json={"token": token_of(second["link"])}).status_code == 200

        assert post(client, f"/ops/invites/{second['invite']['id']}/revoke").status_code == 200
        assert post(client, f"/ops/invites/{second['invite']['id']}/revoke").status_code == 404
        assert accept(visitor, token_of(second["link"])).status_code == 400

        third = invited(client)
        with time_machine.travel(datetime.now(timezone.utc) + timedelta(days=8), tick=False):
            assert accept(visitor, token_of(third["link"])).status_code == 400
    assert get_user_by_email(client.data_dir, NEW) is None


def test_an_invitation_still_works_while_sign_ups_are_switched_off(client):
    admin(client)
    post(client, "/ops/switches/signups", {"off": True})
    token = token_of(invited(client)["link"])
    with TestClient(app) as visitor:
        assert visitor.post("/auth/signup", json={"email": "walk-in@example.com", "password": PASSWORD,
                                                  "display_name": "Walk-in"}).status_code == 503
        assert accept(visitor, token).status_code == 200


def test_inviting_an_address_that_has_an_account_makes_it_a_beta_tester(client):
    person = account(client, PERSON)
    admin(client)
    made = invited(client, PERSON)
    assert made["status"] == "made_beta" and made["account"]["is_beta"] is True and made["account"]["credits_remaining"] == 100
    assert client.get("/ops/invites").json()["invites"] == [] and not [m for m in client.mail if "invited" in m[1]]

    back = post(client, f"/ops/accounts/{person.id}/standard").json()["account"]
    assert (back["is_beta"], back["credits_remaining"]) == (False, 25)
    again = post(client, f"/ops/accounts/{person.id}/beta").json()["account"]
    assert (again["is_beta"], again["credits_remaining"]) == (True, 100)
    assert post(client, "/ops/accounts/nobody/beta").status_code == 404


@pytest.mark.parametrize("email, clue", [
    ("not-an-address", "does not look like an email"),
    (ADMIN, "ADMIN_EMAILS"),                # an invited account is verified on the admin's word; an admin proves its own
])
def test_an_address_that_cannot_be_invited_is_refused(client, email, clue):
    admin(client)
    refused = post(client, "/ops/invites", {"email": email})
    assert refused.status_code == 400 and clue in refused.json()["detail"]


def test_invitations_are_for_admins_and_are_written_down_without_the_address(client):
    account(client, PERSON)
    sign_in(client, PERSON)
    assert client.get("/ops/invites").status_code == 403 and post(client, "/ops/invites", {"email": NEW}).status_code == 403

    admin(client)
    made = invited(client)
    post(client, f"/ops/invites/{made['invite']['id']}/revoke")
    entries = log(client)
    assert [(e["action"], e["target"], e["detail"]) for e in entries[:2]] == [
        ("invite.revoke", made["invite"]["id"], ""), ("invite.create", made["invite"]["id"], "emailed")]
    assert NEW not in json.dumps(entries)


def test_a_beta_tester_gets_the_larger_allowance_each_day_and_the_settings_change_both(client, monkeypatch):
    from kairo.storage.user_store import consume_user_credit, set_beta

    person = account(client, PERSON)
    assert consume_user_credit(client.data_dir, person.id) == 24
    set_beta(client.data_dir, person.id, True)
    assert consume_user_credit(client.data_dir, person.id) == 99

    monkeypatch.setenv("BETA_DAILY_CREDITS", "40")
    monkeypatch.setenv("USER_DAILY_CREDITS", "5")
    with sqlite3.connect(f"{client.data_dir}/users.db") as db:
        db.execute("UPDATE users SET credits_reset_on = '2020-01-01'")      # a new day
    assert consume_user_credit(client.data_dir, person.id) == 39
    set_beta(client.data_dir, person.id, False)
    assert consume_user_credit(client.data_dir, person.id) == 4
