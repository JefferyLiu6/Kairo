"""A reply that stores a task with a due time says whether a reminder email will be sent for it."""
from __future__ import annotations

import sqlite3

import pytest
import time_machine

from kairo.storage import admin_store
from kairo.storage.admin_store import Admin
from kairo.storage.store import load_todos
from kairo.storage.user_store import init_users_db, set_reminders
from kairo.tools import reminders
from tests.graph.conftest import THURSDAY, USER, call, item, todos

ADDED = "Added task: leave for the dentist — due Thu 12 Nov, 4 PM."
DENTIST = "remind me at 4pm to leave for the dentist"


def dentist(chat) -> None:
    chat.model.append(call("add_todos", items=[item("leave for the dentist", None, "16:00")]))


@pytest.fixture
def account(chat):
    """Give the chat's user an account, as a signed-in user has. Its reminder emails are off."""
    init_users_db(chat.data_dir)
    with sqlite3.connect(f"{chat.data_dir}/users.db") as db:
        db.execute("INSERT INTO users (id, email, password_hash, display_name, created_at, updated_at) "
                   "VALUES (?, 'person@example.com', '', 'Person', '2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00')",
                   (USER,))
    return USER


def test_with_reminders_off_the_reply_says_no_email_will_be_sent(chat, account):
    dentist(chat)
    assert chat(DENTIST) == f"{ADDED}\n{reminders.OFF}"
    assert todos(chat) == [("leave for the dentist", "2026-11-12T16:00:00", False)]
    assert "no email will be sent" in reminders.OFF and "Account security" in reminders.OFF


def test_with_reminders_on_the_reply_says_an_email_will_be_sent(chat, account):
    with time_machine.travel(THURSDAY, tick=False):
        set_reminders(chat.data_dir, account, True)
    dentist(chat)
    assert chat(DENTIST) == f"{ADDED}\n{reminders.WILL_BE_SENT}"

    chat.model.append(call("add_todos", items=[item("call the bank", "2026-11-13", "09:00"),
                                               item("post the letter", "2026-11-13", "17:30")]))
    assert chat("tomorrow remind me at 9 to call the bank and at 5:30pm to post the letter").endswith(
        reminders.WILL_BE_SENT_EACH)


def test_while_an_admin_has_reminders_stopped_the_reply_does_not_promise_one(chat, account):
    set_reminders(chat.data_dir, account, True)
    admin_store.set_switch(chat.data_dir, "reminders", True, Admin(id="a", email="admin@example.com"))
    dentist(chat)
    assert chat(DENTIST) == f"{ADDED}\n{reminders.PAUSED}"


def test_the_line_about_the_email_is_never_reworded(chat, account):
    """The voice model rewords the rest of the reply and is not shown this line at all."""
    dentist(chat)
    chat.voice = lambda draft: "Got it: leave for the dentist is on your list, due Thu 12 Nov at 4 PM. I'll remind you!"

    reply = chat(DENTIST)
    assert chat.voiced == [{"user_message": DENTIST, "draft": ADDED}]
    assert reply == f"Got it: leave for the dentist is on your list, due Thu 12 Nov at 4 PM. I'll remind you!\n{reminders.OFF}"

    # The models read the draft next turn, and it says the same about the email.
    chat.model.append(call("list_todos"))
    chat("what's on my list")
    assert chat.asked[1]["turns"][1] == ("assistant", f"{ADDED}\n{reminders.OFF}")


def test_a_task_with_no_due_time_and_one_that_is_checked_off_say_nothing_about_email(chat, account):
    chat.model.append(call("add_todos", items=[item("fix figure 3", "2026-11-13")]))
    assert chat("add todo fix figure 3 due friday") == "Added task: fix figure 3 — due Fri 13 Nov."

    dentist(chat)
    chat(DENTIST)
    task_id = next(t.id for t in load_todos(USER, chat.data_dir).items if t.title == "leave for the dentist")
    chat.model.append(call("complete_todo", task_id=task_id))
    assert chat("done leave for the dentist") == "Checked off: leave for the dentist."


def test_a_due_time_that_has_already_passed_is_not_promised_an_email(chat, account):
    set_reminders(chat.data_dir, account, True)
    chat.model.append(call("add_todos", items=[item("stand up", None, "09:00")]))       # it is 10 AM
    assert chat("remind me at 9am to stand up") == "Added task: stand up — due Thu 12 Nov, 9 AM."


def test_tasks_that_belong_to_no_account_say_nothing_about_email(chat):
    """A script or an eval runs the graph for a user id with no account: there is nobody to email."""
    dentist(chat)
    assert chat(DENTIST) == ADDED
