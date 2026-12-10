"""Reminder emails: what a pass of the loop sends and when, with the clock moved; who can turn
them on and off; and what is kept about them."""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import time_machine
from fastapi.testclient import TestClient

from kairo.api import account_data, reminders
from kairo.api import account_mail as mail
from kairo.api.app import app
from kairo.storage import admin_store, identity, reminder_store
from kairo.storage.admin_store import Admin
from kairo.storage.store import TodoData, TodoItem, load_todos, save_todos, todo_complete, update_todo
from kairo.storage.user_store import (create_demo_user, create_session, create_user, get_session_user,
                                      get_user_by_email, init_users_db, reminder_settings, set_account_disabled,
                                      set_reminders)

PASSWORD = "long-test-passphrase"
EMAIL = "person@example.com"
TORONTO = ZoneInfo("America/Toronto")
OPERATOR = Admin(id="admin-id", email="admin@example.com")


def at(hour: int, minute: int = 0, second: int = 0, day: int = 12) -> datetime:
    """A moment on Thursday 12 November 2026 in Toronto, or on another day of that month."""
    return datetime(2026, 11, day, hour, minute, second, tzinfo=TORONTO)


MORNING = at(9)


@pytest.fixture
def data_dir(tmp_path, account_mail):
    init_users_db(str(tmp_path))
    return str(tmp_path)


def person(data_dir: str, email: str = EMAIL, zone: str = "America/Toronto", on: bool = True, when: datetime = MORNING):
    """A verified account whose browser was last seen in `zone`, with reminder emails on since `when`."""
    with time_machine.travel(when, tick=False):
        user = create_user(data_dir, email, PASSWORD, "Person")
        identity.mark_email_verified(data_dir, user.id)
        assert get_session_user(data_dir, create_session(data_dir, user.id), zone=zone) is not None
        if on:
            set_reminders(data_dir, user.id, True)
    return user


def task(data_dir: str, user, title: str, due: str | None) -> TodoItem:
    todos = load_todos(user.id, data_dir)
    todos.items.append(TodoItem(title=title, due=due))
    save_todos(todos, user.id, data_dir)
    return todos.items[-1]


def run_pass(data_dir: str, moment: datetime):
    with time_machine.travel(moment, tick=False):
        return reminders.send_due_reminders(data_dir)


def outcomes(data_dir: str, user) -> list[tuple[str, str]]:
    return [(one.due[11:16], one.status) for one in reminder_store.reminders_of(data_dir, user.id)]


def provider_down(to, subject, body):
    raise RuntimeError("the mail provider is down")


# ── On time ───────────────────────────────────────────────────────────────────

def test_a_task_is_emailed_when_its_due_time_comes_and_only_once(data_dir, account_mail):
    user = person(data_dir)
    task(data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")

    assert run_pass(data_dir, at(15, 59)).sent == 0
    assert account_mail == []

    assert run_pass(data_dir, at(16, 0, 20)).sent == 1
    (to, subject, body), = account_mail
    assert (to, subject) == (EMAIL, "Reminder: leave for the dentist")
    assert body.startswith("leave for the dentist\nDue Thu 12 Nov, 4 PM (America/Toronto time).")
    assert "late" not in body
    assert re.search(r"^https://kairo\.example/reminders/off#token=[A-Za-z0-9_-]{40,}$", body, re.M)

    for minute in (1, 2, 30):
        assert run_pass(data_dir, at(16, minute)) == reminders.PassResult()
    assert len(account_mail) == 1
    assert outcomes(data_dir, user) == [("16:00", "sent")]


def test_the_time_is_the_accounts_own_not_the_servers(data_dir, account_mail):
    user = person(data_dir, zone="Asia/Taipei")
    task(data_dir, user, "call home", "2026-11-13T08:00:00")     # 8 AM Friday in Taipei is 7 PM Thursday in Toronto

    assert run_pass(data_dir, at(18, 59)).sent == 0
    assert run_pass(data_dir, at(19, 0, 5)).sent == 1
    assert "Due Fri 13 Nov, 8 AM (Asia/Taipei time)." in account_mail[0][2]


def test_only_an_open_task_with_a_due_time_is_emailed(data_dir, account_mail):
    user = person(data_dir)
    task(data_dir, user, "due on a day, with no time", "2026-11-12")
    task(data_dir, user, "no due date", None)
    done = task(data_dir, user, "already done", "2026-11-12T16:00:00")
    todo_complete(done.id, user.id, data_dir)

    for moment in (at(16, 0, 30), at(23, 59), at(0, 1, day=13)):
        assert run_pass(data_dir, moment) == reminders.PassResult()
    assert account_mail == [] and outcomes(data_dir, user) == []


def test_a_task_added_with_a_time_already_past_is_not_emailed(data_dir, account_mail):
    user = person(data_dir)
    run_pass(data_dir, at(16, 0))
    task(data_dir, user, "said too late", "2026-11-12T15:50:00")     # added at 4 PM for 3:50 PM

    assert run_pass(data_dir, at(16, 1)) == reminders.PassResult()
    assert account_mail == []


# ── Late, and too late ────────────────────────────────────────────────────────

def test_after_downtime_a_reminder_up_to_an_hour_old_is_sent_and_says_it_is_late(data_dir, account_mail):
    user = person(data_dir)
    task(data_dir, user, "take the bread out", "2026-11-12T15:45:00")
    run_pass(data_dir, at(15, 30))              # the last pass before the server went down

    result = run_pass(data_dir, at(16, 20))     # back up 35 minutes after the task was due
    assert (result.sent, result.late) == (1, 1)
    assert "This reminder is late: Kairo could not send it at the time it was due." in account_mail[0][2]
    assert "Due Thu 12 Nov, 3:45 PM" in account_mail[0][2]


def test_a_reminder_more_than_an_hour_old_is_not_sent(data_dir, account_mail):
    user = person(data_dir)
    task(data_dir, user, "an hour and twenty ago", "2026-11-12T15:00:00")
    task(data_dir, user, "exactly an hour ago", "2026-11-12T15:20:00")
    run_pass(data_dir, at(14, 0))

    result = run_pass(data_dir, at(16, 20))
    assert (result.sent, result.late, result.missed) == (1, 1, 1)
    assert [subject for _to, subject, _body in account_mail] == ["Reminder: exactly an hour ago"]
    assert outcomes(data_dir, user) == [("15:00", "missed"), ("15:20", "sent")]

    assert run_pass(data_dir, at(16, 21)) == reminders.PassResult()      # the missed one is settled, not retried
    assert len(account_mail) == 1


# ── Restart ───────────────────────────────────────────────────────────────────

def test_a_restart_neither_sends_one_again_nor_loses_one(data_dir, account_mail):
    """Nothing about reminders is kept in memory: a pass reads where it is from reminders.db."""
    user = person(data_dir)
    task(data_dir, user, "first", "2026-11-12T16:00:00")
    task(data_dir, user, "second", "2026-11-12T16:10:00")
    assert run_pass(data_dir, at(16, 0, 10)).sent == 1

    # The process stops here and comes back at 4:30 PM.
    result = run_pass(data_dir, at(16, 30))
    assert (result.sent, result.late) == (1, 1)
    assert [subject for _to, subject, _body in account_mail] == ["Reminder: first", "Reminder: second"]
    assert run_pass(data_dir, at(16, 31)) == reminders.PassResult()


def test_a_process_that_dies_after_noticing_a_task_sends_it_when_it_is_back(data_dir, account_mail, monkeypatch):
    user = person(data_dir)
    task(data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")

    def die(*_args):
        raise SystemExit("killed")

    with monkeypatch.context() as dying:
        dying.setattr(reminders, "settle_waiting", die)
        with pytest.raises(SystemExit):
            run_pass(data_dir, at(16, 0, 10))
    assert account_mail == [] and outcomes(data_dir, user) == [("16:00", "waiting")]

    assert run_pass(data_dir, at(16, 2)).sent == 1
    assert run_pass(data_dir, at(16, 3)) == reminders.PassResult()
    assert len(account_mail) == 1


def test_a_send_the_mail_provider_refuses_is_tried_again_until_it_is_too_late(data_dir, account_mail, monkeypatch):
    user = person(data_dir)
    task(data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")
    task(data_dir, user, "water the ferns", "2026-11-12T16:00:00")
    attempts = []

    def refuse(to, subject, body):
        attempts.append(subject)
        raise identity.IdentityUnavailable("Account email provider rejected delivery (HTTP 500)")

    with monkeypatch.context() as down:
        down.setattr(mail, "send_message", refuse)
        assert run_pass(data_dir, at(16, 0, 10)).refused == 1
        assert len(attempts) == 1                     # the second is not tried while the provider is refusing
        assert run_pass(data_dir, at(16, 1)).refused == 1
    assert outcomes(data_dir, user) == [("16:00", "waiting"), ("16:00", "waiting")]

    assert run_pass(data_dir, at(16, 2)).sent == 2    # the provider is back
    assert len(account_mail) == 2

    task(data_dir, user, "never got through", "2026-11-12T17:00:00")
    with monkeypatch.context() as down:
        down.setattr(mail, "send_message", refuse)
        assert run_pass(data_dir, at(17, 0, 10)).refused == 1
        assert run_pass(data_dir, at(18, 0, 30)).missed == 1
    assert len(account_mail) == 2


def test_a_task_list_that_cannot_be_read_is_looked_at_again_later(data_dir, account_mail):
    user = person(data_dir)
    kept = task(data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")
    path = f"{data_dir}/users/{user.id}/todos.json"
    with open(path, "w", encoding="utf-8") as broken:
        broken.write("{not json")

    assert run_pass(data_dir, at(16, 0, 10)) == reminders.PassResult()
    save_todos(TodoData(items=[kept]), user.id, data_dir)
    result = run_pass(data_dir, at(16, 10))
    assert (result.sent, result.late) == (1, 1)


# ── Opted out ─────────────────────────────────────────────────────────────────

def test_an_account_that_has_not_turned_reminders_on_is_sent_nothing(data_dir, account_mail):
    user = person(data_dir, on=False)
    task(data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")
    assert reminder_settings(data_dir, user.id).on is False        # off is what a new account has

    assert run_pass(data_dir, at(16, 0, 10)) == reminders.PassResult()
    assert account_mail == [] and outcomes(data_dir, user) == []

    # Turning them on at 4:30 PM is not a request for what was due before that.
    with time_machine.travel(at(16, 30), tick=False):
        set_reminders(data_dir, user.id, True)
    task(data_dir, user, "pick up the parcel", "2026-11-12T17:00:00")
    assert run_pass(data_dir, at(16, 31)) == reminders.PassResult()
    assert run_pass(data_dir, at(17, 0, 10)).sent == 1
    assert [subject for _to, subject, _body in account_mail] == ["Reminder: pick up the parcel"]


def test_turning_reminders_off_stops_one_that_was_waiting(data_dir, account_mail, monkeypatch):
    user = person(data_dir)
    task(data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")
    with monkeypatch.context() as down:
        down.setattr(mail, "send_message", provider_down)
        assert run_pass(data_dir, at(16, 0, 10)).refused == 1

    set_reminders(data_dir, user.id, False)
    assert run_pass(data_dir, at(16, 1)).dropped == 1
    assert account_mail == [] and outcomes(data_dir, user) == [("16:00", "dropped")]


def test_a_task_finished_or_moved_before_its_reminder_goes_out_is_not_emailed(data_dir, account_mail, monkeypatch):
    user = person(data_dir)
    finished = task(data_dir, user, "finished meanwhile", "2026-11-12T16:00:00")
    moved = task(data_dir, user, "moved meanwhile", "2026-11-12T16:00:00")
    with monkeypatch.context() as down:
        down.setattr(mail, "send_message", provider_down)
        run_pass(data_dir, at(16, 0, 10))

    todo_complete(finished.id, user.id, data_dir)
    update_todo(moved.id, user.id, data_dir, due="2026-11-12T18:00:00")

    assert run_pass(data_dir, at(16, 1)).dropped == 2
    assert account_mail == []
    assert run_pass(data_dir, at(18, 0, 10)).sent == 1             # at its new time
    assert "Due Thu 12 Nov, 6 PM" in account_mail[0][2]


def test_a_reminder_follows_the_due_time_the_task_has_now(data_dir, account_mail):
    """A task's due time can be changed after it was added (update_todos): moved, or taken off."""
    user = person(data_dir)
    later = task(data_dir, user, "moved later", "2026-11-12T16:00:00")
    sooner = task(data_dir, user, "moved sooner", "2026-11-12T20:00:00")
    cleared = task(data_dir, user, "deadline taken off", "2026-11-12T16:00:00")
    day_only = task(data_dir, user, "now due on a day", "2026-11-12T16:00:00")
    run_pass(data_dir, at(15, 0))

    update_todo(later.id, user.id, data_dir, due="2026-11-12T18:00:00")
    update_todo(sooner.id, user.id, data_dir, due="2026-11-12T15:30:00")
    update_todo(cleared.id, user.id, data_dir, clear_due=True)
    update_todo(day_only.id, user.id, data_dir, due="2026-11-12")

    assert run_pass(data_dir, at(15, 30, 10)).sent == 1
    assert run_pass(data_dir, at(16, 0, 10)) == reminders.PassResult()     # nothing at the old time
    assert run_pass(data_dir, at(18, 0, 10)).sent == 1
    assert run_pass(data_dir, at(20, 0, 10)) == reminders.PassResult()
    assert [subject for _to, subject, _body in account_mail] == ["Reminder: moved sooner", "Reminder: moved later"]
    assert outcomes(data_dir, user) == [("15:30", "sent"), ("18:00", "sent")]


def test_a_task_moved_after_its_reminder_went_out_gets_one_at_its_new_time(data_dir, account_mail):
    user = person(data_dir)
    postponed = task(data_dir, user, "call the bank", "2026-11-12T16:00:00")
    assert run_pass(data_dir, at(16, 0, 10)).sent == 1

    update_todo(postponed.id, user.id, data_dir, title="call the bank about the card", due="2026-11-13T09:00:00")
    assert run_pass(data_dir, at(16, 1)) == reminders.PassResult()
    assert run_pass(data_dir, at(9, 0, 10, day=13)).sent == 1
    assert account_mail[1][1] == "Reminder: call the bank about the card"
    assert "Due Fri 13 Nov, 9 AM" in account_mail[1][2]

    # Moved to a time that has already gone by: it did not come due since the account was last looked at.
    update_todo(postponed.id, user.id, data_dir, due="2026-11-13T08:00:00")
    assert run_pass(data_dir, at(9, 1, day=13)) == reminders.PassResult()
    assert len(account_mail) == 2


def test_a_disabled_account_an_unverified_one_and_a_demo_are_sent_nothing(data_dir, account_mail):
    disabled = person(data_dir, "disabled@example.com")
    set_account_disabled(data_dir, disabled.id, True)
    unverified = create_user(data_dir, "unverified@example.com", PASSWORD, "Unverified")
    demo, _token = create_demo_user(data_dir)
    for user in (unverified, demo):
        with time_machine.travel(MORNING, tick=False):
            set_reminders(data_dir, user.id, True)
    for user in (disabled, unverified, demo):
        task(data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")

    assert run_pass(data_dir, at(16, 0, 10)) == reminders.PassResult()
    assert account_mail == []


# ── The daily cap ─────────────────────────────────────────────────────────────

def test_an_account_is_sent_no_more_than_its_limit_in_a_day(data_dir, account_mail, monkeypatch):
    monkeypatch.setenv("REMINDER_DAILY_LIMIT", "2")
    user = person(data_dir)
    for minute in (0, 1, 2):
        task(data_dir, user, f"task {minute}", f"2026-11-12T16:0{minute}:00")
    task(data_dir, user, "the next day", "2026-11-13T16:05:00")

    sent = [run_pass(data_dir, at(16, minute, 30)) for minute in (0, 1, 2)]
    assert [(one.sent, one.capped) for one in sent] == [(1, 0), (1, 0), (0, 1)]
    assert [subject for _to, subject, _body in account_mail] == ["Reminder: task 0", "Reminder: task 1"]
    assert outcomes(data_dir, user)[2] == ("16:02", "capped")

    assert run_pass(data_dir, at(16, 3)) == reminders.PassResult()     # the capped one is settled, not sent later
    assert run_pass(data_dir, at(16, 5, 30, day=13)).sent == 1         # more than 24 hours after the first two
    assert len(account_mail) == 3


def test_the_whole_service_has_a_limit_too(data_dir, account_mail, monkeypatch):
    monkeypatch.setenv("REMINDER_DAILY_LIMIT_TOTAL", "1")
    first, second = person(data_dir, "a@example.com"), person(data_dir, "b@example.com")
    for user in (first, second):
        task(data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")

    result = run_pass(data_dir, at(16, 0, 10))
    assert (result.sent, result.capped) == (1, 1)
    assert len(account_mail) == 1


# ── The admin switch ──────────────────────────────────────────────────────────

def test_an_admin_can_stop_reminder_emails_without_a_deploy(data_dir, account_mail):
    user = person(data_dir)
    task(data_dir, user, "while it was off", "2026-11-12T16:00:00")
    task(data_dir, user, "long before it came back", "2026-11-12T14:30:00")
    assert run_pass(data_dir, at(14, 0)) == reminders.PassResult()

    admin_store.set_switch(data_dir, "reminders", True, OPERATOR)
    for moment in (at(14, 30, 10), at(16, 0, 10), at(16, 5)):
        assert run_pass(data_dir, moment) is None
    assert account_mail == [] and outcomes(data_dir, user) == []

    # Back on at 4:10 PM: handled as after downtime. Ten minutes late is sent and says so; 100 minutes is not sent.
    admin_store.set_switch(data_dir, "reminders", False, OPERATOR)
    result = run_pass(data_dir, at(16, 10))
    assert (result.sent, result.late, result.missed) == (1, 1, 1)
    assert [subject for _to, subject, _body in account_mail] == ["Reminder: while it was off"]
    assert "This reminder is late" in account_mail[0][2]


# ── What an email says ────────────────────────────────────────────────────────

def test_a_long_title_with_line_breaks_makes_a_one_line_subject():
    subject, body = reminders.reminder_message(
        "call the\nclinic " + "and ask " * 40, "2026-11-12T09:05:00", "America/Toronto", late=False,
        origin="https://kairo.example", off_link="https://kairo.example/reminders/off#token=abc")
    assert "\n" not in subject and len(subject) <= len("Reminder: ") + 150 and subject.endswith("…")
    assert "Due Thu 12 Nov, 9:05 AM (America/Toronto time)." in body
    assert body.splitlines()[-1] == "https://kairo.example/reminders/off#token=abc"


def test_nothing_about_a_person_is_logged_when_a_send_fails(data_dir, monkeypatch, caplog):
    user = person(data_dir)
    task(data_dir, user, "a private errand", "2026-11-12T16:00:00")

    def refuse(to, subject, body):
        raise RuntimeError(f"could not send {subject!r} to {to}")

    monkeypatch.setattr(mail, "send_message", refuse)
    with caplog.at_level("DEBUG"):
        run_pass(data_dir, at(16, 0, 10))
    assert "delivery failed" in caplog.text
    assert EMAIL not in caplog.text and "private errand" not in caplog.text


# ── The loop ──────────────────────────────────────────────────────────────────

def test_the_loop_makes_a_pass_and_survives_one_that_fails(data_dir, monkeypatch):
    monkeypatch.setenv("REMINDER_CHECK_SECONDS", "1")
    passes = []

    def one_pass(where):
        passes.append(where)
        if len(passes) == 1:
            raise RuntimeError("database is locked")
        reminders.stop()

    monkeypatch.setattr(reminders, "send_due_reminders", one_pass)
    thread = reminders.start(data_dir)
    thread.join(timeout=10)
    assert passes == [data_dir, data_dir] and not thread.is_alive()


def test_the_loop_does_not_run_when_its_interval_is_zero(data_dir, monkeypatch):
    monkeypatch.setenv("REMINDER_CHECK_SECONDS", "0")
    assert reminders.start(data_dir) is None


# ── The account's switch ──────────────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch, account_mail):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GOOGLE_CALENDAR_BACKGROUND_SYNC_SECONDS", "0")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    init_users_db(str(tmp_path))
    with TestClient(app, headers={"X-Timezone": "Asia/Taipei"}) as c:
        c.data_dir = str(tmp_path)
        c.mail = account_mail
        yield c


def signed_in(client, email: str = EMAIL):
    assert client.post("/auth/signup", json={
        "email": email, "password": PASSWORD, "display_name": "Person"}).status_code == 200
    link = [body for to, subject, body in client.mail if to == email and subject.startswith("Verify")][-1]
    token = re.search(r"#token=([A-Za-z0-9_-]+)", link)[1]
    assert client.post("/auth/verification/confirm", json={"token": token, "password": PASSWORD}).status_code == 200
    assert client.post("/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    client.mail.clear()
    return get_user_by_email(client.data_dir, email)


def post(client, path: str, body: dict):
    csrf = client.get("/auth/csrf").json()["csrf_token"]
    return client.post(path, json=body, headers={"X-CSRF-Token": csrf})


def off_token(body: str) -> str:
    return re.search(r"/reminders/off#token=([A-Za-z0-9_-]+)", body)[1]


def test_reminders_are_off_until_the_account_turns_them_on_and_it_is_told_by_email(client):
    user = signed_in(client)
    status = client.get("/auth/reminders").json()
    assert status == {"on": False, "email": EMAIL, "timezone": "Asia/Taipei", "daily_limit": 20,
                      "available": True, "paused": False}

    assert client.post("/auth/reminders", json={"on": True}).status_code == 403       # no CSRF token
    assert reminder_settings(client.data_dir, user.id).on is False

    turned_on = post(client, "/auth/reminders", {"on": True})
    assert turned_on.status_code == 200 and turned_on.json()["on"] is True
    (to, subject, body), = client.mail
    assert (to, subject) == (EMAIL, "Kairo reminder emails are on")
    assert "time zone your browser last reported: Asia/Taipei." in body and "at most 20 reminders" in body
    assert off_token(body)

    assert post(client, "/auth/reminders", {"on": True}).json()["on"] is True          # already on: no second email
    assert len(client.mail) == 1

    assert post(client, "/auth/reminders", {"on": False}).json()["on"] is False
    assert reminder_settings(client.data_dir, user.id).on is False


def test_the_accounts_timezone_is_the_last_one_its_browser_reported(client):
    user = signed_in(client)
    assert reminder_settings(client.data_dir, user.id).timezone == "Asia/Taipei"

    client.get("/auth/me", headers={"X-Timezone": "Europe/Lisbon"})
    assert reminder_settings(client.data_dir, user.id).timezone == "Europe/Lisbon"
    for unusable in ("Mars/Olympus", ""):
        client.get("/auth/me", headers={"X-Timezone": unusable})
        assert reminder_settings(client.data_dir, user.id).timezone == "Europe/Lisbon"


def test_reminders_stay_off_when_the_confirmation_cannot_be_sent(client, monkeypatch):
    user = signed_in(client)

    def refuse(to, subject, body):
        raise identity.IdentityUnavailable("Account email provider rejected delivery (HTTP 401)")

    monkeypatch.setattr(mail, "send_message", refuse)
    refused = post(client, "/auth/reminders", {"on": True})
    assert (refused.status_code, refused.json()["detail"]) == (503, reminders.NOT_SENT)
    assert reminder_settings(client.data_dir, user.id).on is False

    monkeypatch.delenv("SMTP_HOST")                       # no way to send mail at all
    assert client.get("/auth/reminders").json()["available"] is False
    unavailable = post(client, "/auth/reminders", {"on": True})
    assert (unavailable.status_code, unavailable.json()["detail"]) == (503, reminders.UNAVAILABLE)


def test_turning_reminders_on_is_limited_because_each_time_sends_an_email(client):
    signed_in(client)
    for _ in range(5):
        assert post(client, "/auth/reminders", {"on": True}).status_code == 200
        assert post(client, "/auth/reminders", {"on": False}).status_code == 200
    assert post(client, "/auth/reminders", {"on": True}).status_code == 429
    assert len(client.mail) == 5


def test_a_demo_has_no_reminder_emails(client):
    assert client.post("/auth/demo", json={}).status_code == 201
    assert client.get("/auth/reminders").status_code == 403
    assert post(client, "/auth/reminders", {"on": True}).status_code == 403
    assert client.mail == []


def test_the_link_in_an_email_turns_reminders_off_without_signing_in(client):
    taipei = ZoneInfo("Asia/Taipei")
    with time_machine.travel(datetime(2026, 11, 12, 7, 0, tzinfo=taipei), tick=True):
        user = signed_in(client)
        post(client, "/auth/reminders", {"on": True})
        task(client.data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")
        run_pass(client.data_dir, datetime(2026, 11, 12, 16, 0, 10, tzinfo=taipei))
        reminder = client.mail[-1]
        assert reminder[1] == "Reminder: leave for the dentist"

        with TestClient(app) as stranger:                     # no session and no CSRF token: only the link
            assert stranger.post("/auth/reminders/off", json={"token": "x" * 43}).status_code == 400
            assert reminder_settings(client.data_dir, user.id).on is True
            # A form post from another site is not JSON and is refused before the token is looked at.
            assert stranger.post("/auth/reminders/off", data={"token": off_token(reminder[2])}).status_code == 415

            turned_off = stranger.post("/auth/reminders/off", json={"token": off_token(reminder[2])})
            assert turned_off.status_code == 200 and "Reminder emails are off" in turned_off.json()["detail"]
            assert reminder_settings(client.data_dir, user.id).on is False
            assert stranger.post("/auth/reminders/off", json={"token": off_token(reminder[2])}).status_code == 200

    with open(f"{client.data_dir}/reminders.db", "rb") as stored:
        assert off_token(reminder[2]).encode() not in stored.read()      # only a hash of the link is kept


def test_a_link_stops_working_after_ninety_days(data_dir):
    user = person(data_dir)
    token = reminder_store.new_off_link(data_dir, user.id, MORNING)
    assert reminder_store.off_link_account(data_dir, token, MORNING + timedelta(days=89)) == user.id
    assert reminder_store.off_link_account(data_dir, token, MORNING + timedelta(days=91)) is None
    reminder_store.new_off_link(data_dir, user.id, MORNING + timedelta(days=91))      # the old row is deleted on the way
    assert reminder_store.off_link_account(data_dir, token, MORNING) is None


# ── What is kept, exported and erased ─────────────────────────────────────────

def test_the_record_holds_no_title_and_is_deleted_after_thirty_days(data_dir, account_mail):
    user = person(data_dir)
    task(data_dir, user, "a private errand", "2026-11-12T16:00:00")
    task(data_dir, user, "a month later", "2026-12-13T16:00:00")
    run_pass(data_dir, at(16, 0, 10))
    with open(f"{data_dir}/reminders.db", "rb") as stored:
        assert b"private errand" not in stored.read()

    run_pass(data_dir, datetime(2026, 12, 13, 16, 0, 10, tzinfo=TORONTO))
    assert [one.due for one in reminder_store.reminders_of(data_dir, user.id)] == ["2026-12-13T16:00:00"]


def test_the_export_has_the_setting_and_the_reminders_and_deleting_the_account_erases_them(data_dir, account_mail):
    user = person(data_dir)
    kept = task(data_dir, user, "leave for the dentist", "2026-11-12T16:00:00")
    run_pass(data_dir, at(16, 0, 10))
    link = off_token(account_mail[0][2])

    with zipfile.ZipFile(io.BytesIO(account_data.export_account(data_dir, user))) as archive:
        account = json.loads(archive.read("account.json"))
        (sent,) = json.loads(archive.read("reminders.json"))
    assert account["timezone"] == "America/Toronto" and account["reminder_emails_on_since"].startswith("2026-11-12T14:00")
    assert (sent["task_id"], sent["due"], sent["status"]) == (kept.id, "2026-11-12T16:00:00", "sent")

    account_data.erase_account_data(data_dir, user.id)
    assert reminder_store.reminders_of(data_dir, user.id) == []
    assert reminder_store.checked_until(data_dir, user.id) is None
    assert reminder_store.off_link_account(data_dir, link, at(16, 1)) is None
