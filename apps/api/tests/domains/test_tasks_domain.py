"""The tasks domain: what each tool proposes, checks and reads."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from kairo.domains.catalog import DOMAINS
from kairo.domains.registry import Answer, ToolContext
from kairo.storage.store import TodoData, TodoItem, save_todos

NOW = datetime(2026, 11, 12, 10, 0, tzinfo=ZoneInfo("America/Toronto"))
USER = "tasks-user"


def ctx(tmp_path, message="") -> ToolContext:
    return ToolContext(user_id=USER, thread_id="pm-tasks", data_dir=str(tmp_path), now=NOW, message=message)


def call(name: str, tmp_path, message="", **args):
    tool = DOMAINS.tool(name)
    parsed = tool.args.model_validate(args)
    context = ctx(tmp_path, message)
    return tool, parsed, context


def seed(tmp_path, *titles, done=()):
    save_todos(TodoData(items=[TodoItem(id=f"t{i}", title=title, done=title in done)
                               for i, title in enumerate(titles, 1)]), USER, str(tmp_path))


def item(title, due_date=None, due_time=None, said=""):
    return {"title": title, "due_date": due_date, "due_time": due_time, "said": said}


def test_the_coordinator_is_shown_the_open_tasks_so_it_knows_what_is_on_the_list(tmp_path):
    tasks = DOMAINS.domain("tasks")
    assert tasks.context(ctx(tmp_path)) == "The to-do list is empty."
    seed(tmp_path, "email advisor", "buy cat food", "renew passport", done=("renew passport",))
    assert tasks.context(ctx(tmp_path)).splitlines() == ["Open tasks on the to-do list (the id of each task is in brackets):", "- [t1] email advisor", "- [t2] buy cat food"]


# ── add_todos ─────────────────────────────────────────────────────────────────

def test_a_list_becomes_one_command_per_task(tmp_path):
    tool, args, context = call("add_todos", tmp_path, items=[item("email advisor"), item("buy cat food")])
    actions = tool.propose(args, context)
    assert [(a.action_type, a.payload["title"], a.payload.get("due")) for a in actions] == [
        ("todo_add", "email advisor", None), ("todo_add", "buy cat food", None)]
    assert actions[0].summary == "Add todo: email advisor"


def test_a_due_date_and_time_are_carried_into_the_command(tmp_path):
    tool, args, context = call("add_todos", tmp_path, items=[
        item("fix figure 3", "2026-11-13"), item("Acme logo v2", "2026-11-16", "17:00")])
    assert [a.payload["due"] for a in tool.propose(args, context)] == ["2026-11-13", "2026-11-16T17:00:00"]


def test_a_task_that_is_already_on_the_list_with_the_same_due_date_is_not_added_again(tmp_path):
    save_todos(TodoData(items=[TodoItem(id="t1", title="send investor update", due="2026-11-13"),
                               TodoItem(id="t2", title="fix figure 3")]), USER, str(tmp_path))
    # A model sometimes repeats the previous message's task alongside the new one.
    tool, args, context = call("add_todos", tmp_path, "Add todo: review Q4 hiring plan", items=[
        item("Send investor update", "2026-11-13"), item("review Q4 hiring plan")])
    assert [a.payload["title"] for a in tool.propose(args, context)] == ["review Q4 hiring plan"]
    # The same title with a new due date is a new task.
    tool, args, context = call("add_todos", tmp_path, "add todo fix figure 3 due friday", items=[item("fix figure 3", "2026-11-13")])
    assert [a.payload["due"] for a in tool.propose(args, context)] == ["2026-11-13"]
    # Nothing new at all is said, not stored.
    tool, args, context = call("add_todos", tmp_path, "add todo fix figure 3", items=[item("fix figure 3")])
    answer = tool.propose(args, context)
    assert isinstance(answer, Answer) and answer.text == "That's already on your list: fix figure 3."


def test_a_time_with_no_date_means_today(tmp_path):
    tool, args, context = call("add_todos", tmp_path, items=[item("leave for the dentist", None, "16:00")])
    assert tool.propose(args, context)[0].payload["due"] == "2026-11-12T16:00:00"


@pytest.mark.parametrize("bad", [
    {"items": []},
    {"items": [item("x", "friday")]},
    {"items": [item("x", "2026-11-13", "5pm")]},
    {"items": [{"title": "x"}]},                    # every field must be present, even if null
])
def test_malformed_arguments_do_not_parse(bad):
    with pytest.raises(ValidationError):
        DOMAINS.tool("add_todos").args.model_validate(bad)


@pytest.mark.parametrize("message, due, clue", [
    ("add todo fix figure 3 due friday", "2026-11-20", "2026-11-13"),      # next week's Friday
    ("remind me to call mom tomorrow", None, "no date"),                   # the date word was dropped
    ("renew passport", "2026-01-14", "past"),
])
def test_a_due_date_that_contradicts_the_message_is_sent_back(tmp_path, message, due, clue):
    tool, args, context = call("add_todos", tmp_path, message, items=[item("x", due)])
    assert clue in tool.check(args, context)


@pytest.mark.parametrize("message, due_time, clue", [
    ("remind me at 4pm to leave for the dentist", None, "16:00"),          # the time was dropped
    ("add a deadline: Acme logo v2 due monday 5pm", "05:00", "17:00"),     # the wrong half of the day
    ("submit the form by 11:30 am tomorrow", "23:30", "11:30"),
])
def test_a_clock_time_in_the_message_must_be_carried_into_the_task(tmp_path, message, due_time, clue):
    tool, args, context = call("add_todos", tmp_path, message, items=[item("x", None, due_time)])
    problem = tool.check(args, context)
    assert problem and "time" in problem and clue in problem


@pytest.mark.parametrize("message, due_date, due_time", [
    ("remind me at 4pm to leave for the dentist", None, "16:00"),
    ("add a deadline: Acme logo v2 due monday 5pm", "2026-11-16", "17:00"),
    ("pack swim bag friday night", "2026-11-13", "20:00"),                  # no clock time given: a pick is allowed
    ("call the dentist at noon", None, "12:00"),
])
def test_a_time_that_agrees_with_the_message_passes(tmp_path, message, due_date, due_time):
    tool, args, context = call("add_todos", tmp_path, message, items=[item("x", due_date, due_time)])
    assert tool.check(args, context) is None


@pytest.mark.parametrize("message", [
    "Please remind me to take my blood pressure pill every morning at 8",
    "water the plants each sunday",
    "stretch daily",
])
def test_something_that_repeats_is_not_accepted_as_a_task(tmp_path, message):
    tool, args, context = call("add_todos", tmp_path, message, items=[item("x")])
    assert "repeat" in tool.check(args, context) and "hand" in tool.check(args, context)


@pytest.mark.parametrize("message, items", [
    ("add todo fix figure 3 due friday", [item("fix figure 3", "2026-11-13")]),
    ("add todo read every chapter of the handbook", [item("read every chapter of the handbook")]),
    ("buy milk", [item("buy milk")]),
    ("brain dump: email advisor, call mom tomorrow", [item("email advisor"), item("call mom", "2026-11-13")]),
])
def test_a_due_date_that_agrees_with_the_message_passes(tmp_path, message, items):
    tool, args, context = call("add_todos", tmp_path, message, items=items)
    assert tool.check(args, context) is None


# ── complete_todo and remove_todo ─────────────────────────────────────────────

def test_completing_a_task_names_the_stored_task_by_id(tmp_path):
    seed(tmp_path, "email advisor about committee date", "buy cat food")
    tool, args, context = call("complete_todo", tmp_path, task_id="t2")
    assert tool.check(args, context) is None
    (action,) = tool.propose(args, context)
    assert action.action_type == "todo_complete" and action.payload["id"] == "t2"
    assert action.summary == "Mark todo complete: buy cat food"


def test_removing_tasks_names_each_in_the_summary_the_user_approves(tmp_path):
    seed(tmp_path, "rotate API keys", "book dentist")
    tool, args, context = call("remove_todos", tmp_path, task_ids=["t1", "t2", "t1"])
    actions = tool.propose(args, context)
    assert [(a.action_type, a.payload["id"], a.summary) for a in actions] == [
        ("todo_remove", "t1", "Remove todo: rotate API keys"), ("todo_remove", "t2", "Remove todo: book dentist")]
    assert all(a.requires_approval for a in actions)


def test_the_card_for_removing_a_task_says_when_it_is_due(tmp_path):
    """Two tasks can share a title, and a title alone does not say which one the user is approving."""
    save_todos(TodoData(items=[
        TodoItem(id="t1", title="email comets parents", due="2026-11-12T17:00"),
        TodoItem(id="t2", title="email comets parents"),
        TodoItem(id="t3", title="book dentist", due="2026-11-13"),
        TodoItem(id="t4", title="buy cat food"),
    ]), USER, str(tmp_path))
    tool, args, context = call("remove_todos", tmp_path, task_ids=["t1", "t2", "t3", "t4"])
    assert [a.summary for a in tool.propose(args, context)] == [
        "Remove todo: email comets parents — due Thu 12 Nov, 5 PM",
        "Remove todo: email comets parents — no due date",     # said, because another task has this title
        "Remove todo: book dentist — due Fri 13 Nov",
        "Remove todo: buy cat food",
    ]


def test_an_id_that_is_not_an_open_task_is_sent_back_and_may_belong_elsewhere(tmp_path):
    seed(tmp_path, "buy cat food", "old thing", done=("old thing",))
    for name, args in (("complete_todo", {"task_id": "nope"}), ("complete_todo", {"task_id": "t2"}),
                       ("remove_todos", {"task_ids": ["t1", "nope"]})):
        tool, parsed, context = call(name, tmp_path, **args)
        problem = tool.check(parsed, context)
        assert "no open task has id" in problem and "a habit, a calendar event" in problem


def test_the_tasks_shown_to_the_model_carry_their_ids_and_due_dates(tmp_path):
    save_todos(TodoData(items=[TodoItem(id="t1", title="rotate API keys", due="2026-11-20"),
                               TodoItem(id="t2", title="book dentist"), TodoItem(id="t3", title="done", done=True)]),
               USER, str(tmp_path))
    shown = DOMAINS.domain("tasks").context(ctx(tmp_path, ""))
    assert shown.splitlines()[1:] == ["- [t1] rotate API keys — due Fri 20 Nov", "- [t2] book dentist"]


# ── list_todos ────────────────────────────────────────────────────────────────

def test_the_list_names_every_open_task_with_its_due_date(tmp_path):
    save_todos(TodoData(items=[
        TodoItem(id="t1", title="email advisor"),
        TodoItem(id="t2", title="fix figure 3", due="2026-11-13"),
        TodoItem(id="t3", title="renew library books", done=True),
    ]), USER, str(tmp_path))
    tool, args, context = call("list_todos", tmp_path)

    text = tool.read(args, context)

    assert text.splitlines() == ["Your open tasks:", "- email advisor", "- fix figure 3 — due Fri 13 Nov",
                                 "Done: 1."]


def test_an_empty_list_says_so(tmp_path):
    tool, args, context = call("list_todos", tmp_path)
    assert tool.read(args, context) == "You have no open tasks."


@pytest.mark.parametrize("message, task_id, problem", [
    ("done email advisor", "t1", None),                                   # named, and one of the two it names
    ("done email advisor", "t3", "does not name 'buy cat food'"),         # the words point elsewhere
    ("done with it", "t3", None),                                         # only pointing: the conversation decides
    ("delete the second one", "t2", None),
    ("the funding one", "t3", "nothing here mentions “funding”"),         # nothing about funding is open
    ("done the dentist thing", "t1", "nothing here mentions “dentist”"),
])
def test_a_task_picked_by_id_is_held_to_the_users_words(tmp_path, message, task_id, problem):
    seed(tmp_path, "email advisor", "email advisor about committee date", "buy cat food")
    tool, args, context = call("complete_todo", tmp_path, message, task_id=task_id)
    found = tool.check(args, context)
    assert found is None if problem is None else problem in found


def test_deleting_everything_is_not_held_to_any_title(tmp_path):
    seed(tmp_path, "email advisor", "buy cat food")
    tool, args, context = call("remove_todos", tmp_path, "Delete all my todos", task_ids=["t1", "t2"])
    assert tool.check(args, context) is None


# ── Several tasks in one message: each is held to its own words ──────────────

LIST = ("thx. now todos pls: finish ch3 discussion section, fix figs 3.4 + 3.5 in R, grade 42 lab reports from "
        "section 1 by thu, pick slides for journal club paper")


def test_a_figure_number_is_not_read_as_a_date(tmp_path):
    said = "okafor wants extra robustness analysis in ch3 before fri ugh. pls add task for it due fri. also set figs 3.4/3.5 due wed"
    tool, args, context = call("add_todos", tmp_path, said, items=[item("extra robustness analysis in ch3", "2026-11-13")])
    assert tool.check(args, context) is None


def test_each_of_several_tasks_is_held_to_the_deadline_its_own_words_give(tmp_path):
    def listed(grading_due):
        return [item("finish ch3 discussion section", said="finish ch3 discussion section"),
                item("fix figs 3.4 + 3.5 in R", said="fix figs 3.4 + 3.5 in R"),
                item("grade 42 lab reports from section 1", grading_due, said="grade 42 lab reports from section 1 by thu"),
                item("pick slides for journal club paper", said="pick slides for journal club paper")]

    tool, args, context = call("add_todos", tmp_path, LIST, items=listed("2026-11-19"))
    assert tool.check(args, context) is None
    tool, args, context = call("add_todos", tmp_path, LIST, items=listed("2026-11-20"))        # a Friday
    assert "task 'grade 42 lab reports from section 1': date 2026-11-20 does not match" in tool.check(args, context)
    tool, args, context = call("add_todos", tmp_path, LIST, items=listed(None))                # its deadline was dropped
    assert "task 'grade 42 lab reports from section 1'" in tool.check(args, context)


def test_a_deadline_the_checks_cannot_read_is_not_refused(tmp_path):
    """Only a contradiction is refused. "By end of next week" is not a date word these checks read."""
    said = "book lisbon flights for spring break, and renew my passport by end of next week"
    items = [item("book lisbon flights for spring break", said="book lisbon flights for spring break"),
             item("renew my passport", "2026-11-20", said="renew my passport by end of next week")]
    tool, args, context = call("add_todos", tmp_path, said, items=items)
    assert tool.check(args, context) is None


# ── update_todos ──────────────────────────────────────────────────────────────

def change(task_id, said="", **fields):
    """One change to a task, as update_todos takes it: what is not named stays as it is."""
    return {"task_id": task_id, "new_title": None, "new_due_date": None, "new_due_time": None, "remove_due": False,
            "said": said, **fields}


def thesis(tmp_path):
    save_todos(TodoData(items=[
        TodoItem(id="t1", title="finish ch3 discussion section"),
        TodoItem(id="t2", title="fix figs 3.4 + 3.5 in R"),
        TodoItem(id="t3", title="send slides to okafor", due="2026-11-13T17:00:00"),
        TodoItem(id="t4", title="renew library loan", due="2026-11-16"),
    ]), USER, str(tmp_path))


def updates(tmp_path, message, *changes):
    tool, args, context = call("update_todos", tmp_path, message, changes=list(changes))
    assert tool.check(args, context) is None, tool.check(args, context)
    return [(a.action_type, a.payload, a.summary, a.requires_approval) for a in tool.propose(args, context)]


def test_a_deadline_is_set_on_a_task_that_is_on_the_list_without_asking(tmp_path):
    thesis(tmp_path)
    assert updates(tmp_path, "set the figs task due wednesday", change("t2", new_due_date="2026-11-18")) == [
        ("todo_update", {"id": "t2", "title": None, "due": "2026-11-18", "clear_due": False},
         "Update todo: fix figs 3.4 + 3.5 in R — due Wed 18 Nov", False)]


def test_several_changes_in_one_message_are_each_held_to_their_own_words(tmp_path):
    thesis(tmp_path)
    said = "also set ch3 discussion due thu and figs 3.4/3.5 due wed"
    made = updates(tmp_path, said, change("t1", said="ch3 discussion due thu", new_due_date="2026-11-19"),
                   change("t2", said="figs 3.4/3.5 due wed", new_due_date="2026-11-18"))
    assert [(payload["id"], payload["due"]) for _type, payload, _summary, _asks in made] == [
        ("t1", "2026-11-19"), ("t2", "2026-11-18")]

    tool, args, context = call("update_todos", tmp_path, said, changes=[
        change("t1", said="ch3 discussion due thu", new_due_date="2026-11-19"),
        change("t2", said="figs 3.4/3.5 due wed", new_due_date="2026-11-19")])          # the other task's day
    assert "task 'fix figs 3.4 + 3.5 in R': date 2026-11-19 does not match" in tool.check(args, context)


@pytest.mark.parametrize("message, changed, due, summary", [
    ("push the slides to monday", dict(new_due_date="2026-11-16"), "2026-11-16T17:00:00",        # keeps its time
     "Update todo: send slides to okafor — due Mon 16 Nov, 5 PM"),
    ("slides are due at 3pm now", dict(new_due_time="15:00"), "2026-11-13T15:00:00",              # keeps its day
     "Update todo: send slides to okafor — due Fri 13 Nov, 3 PM"),
    ("move the slides to tuesday 9am", dict(new_due_date="2026-11-17", new_due_time="09:00"), "2026-11-17T09:00:00",
     "Update todo: send slides to okafor — due Tue 17 Nov, 9 AM"),
])
def test_a_new_day_keeps_the_time_and_a_new_time_keeps_the_day(tmp_path, message, changed, due, summary):
    thesis(tmp_path)
    ((_type, payload, said, _asks),) = updates(tmp_path, message, change("t3", **changed))
    assert (payload["due"], said) == (due, summary)


def test_a_deadline_can_be_taken_off_and_a_task_reworded(tmp_path):
    thesis(tmp_path)
    assert updates(tmp_path, "take the deadline off the library loan", change("t4", remove_due=True)) == [
        ("todo_update", {"id": "t4", "title": None, "due": None, "clear_due": True},
         "Update todo: renew library loan — no due date", False)]
    ((_type, payload, summary, _asks),) = updates(
        tmp_path, "rename the library loan task to renew the hendricks wetland book",
        change("t4", new_title="renew the hendricks wetland book"))
    assert payload == {"id": "t4", "title": "renew the hendricks wetland book", "due": None, "clear_due": False}
    assert summary == "Update todo: renew library loan → renew the hendricks wetland book — due Mon 16 Nov"


def test_a_change_that_changes_nothing_is_said_not_stored(tmp_path):
    thesis(tmp_path)
    tool, args, context = call("update_todos", tmp_path, "library loan is due monday",
                               changes=[change("t4", new_due_date="2026-11-16")])
    answer = tool.propose(args, context)
    assert isinstance(answer, Answer) and answer.text == "That's already how it is: renew library loan."


@pytest.mark.parametrize("message, changes, clue", [
    ("set the figs task due wednesday", [change("nope", new_due_date="2026-11-18")], "no open task has id nope"),
    ("set the figs task due wednesday", [change("t2")], "nothing to change"),
    ("set the figs task due wednesday", [change("t2", new_due_date="2026-11-19")], "does not match the message"),
    ("set the figs task due wednesday", [change("t1", new_due_date="2026-11-18")], "the message does not name"),
    ("figs were due last monday", [change("t2", new_due_date="2026-11-09")], "past"),
    ("figs due wednesday at 5pm", [change("t2", new_due_date="2026-11-18")], "17:00"),          # the time was dropped
    ("figs due at 5pm", [change("t2", new_due_time="17:00")], "give new_due_date with the time"),
    ("take the deadline off the slides", [change("t3", remove_due=True, new_due_date="2026-11-16")], "not both"),
    ("figs due wed", [change("t2", new_due_date="2026-11-18"), change("t2", new_due_time="09:00")], "changed twice"),
])
def test_a_change_that_cannot_be_right_is_refused_with_the_reason(tmp_path, message, changes, clue):
    thesis(tmp_path)
    tool, args, context = call("update_todos", tmp_path, message, changes=changes)
    assert clue in tool.check(args, context)


def test_a_message_that_names_no_task_leaves_the_choice_to_the_conversation(tmp_path):
    thesis(tmp_path)
    for message in ("move its deadline to friday", "actually make that due friday", "postpone it to friday"):
        tool, args, context = call("update_todos", tmp_path, message, changes=[change("t4", new_due_date="2026-11-13")])
        assert tool.check(args, context) is None, message
