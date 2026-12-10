"""Checks that compare a proposal with the message's own wording. A message they cannot read is not checked."""
from __future__ import annotations

import pytest

from datetime import date, datetime
from zoneinfo import ZoneInfo

from kairo.domains.checks import (clocks_the_wording_could_mean, dates_the_wording_allows, named_in, own_parts,
                                  range_the_wording_gives, repeat_problem, times_the_wording_gives)

THURSDAY = datetime(2026, 11, 12, 10, 0, tzinfo=ZoneInfo("America/Toronto"))


@pytest.mark.parametrize("say, times", [
    ("client call with Northwind thurs 2-3pm", {"14:00", "15:00"}),
    ("workshop 11-1pm on friday", {"11:00", "13:00"}),
    ("standup 9:30 to 10am", {"09:30", "10:00"}),
    ("lunch 12-1pm", {"12:00", "13:00"}),
    ("add shift tomorrow 7pm to 7:30am", {"19:00", "07:30"}),
    ("move the discovery call to 4pm", {"16:00"}),
    ("dinner at 7", set()),                       # a bare hour does not say which half of the day
    ("night shift 1900-0730 fri sat sun", set()),  # not a form this reads
])
def test_clock_times_and_ranges_stated_in_a_message(say, times):
    assert times_the_wording_gives(say) == times


@pytest.mark.parametrize("say, stated", [
    ("client call with Northwind thurs 2-3pm", ("14:00", "15:00")),
    ("workshop 11-1pm on friday", ("11:00", "13:00")),
    ("add shift tomorrow 7pm to 7:30am", ("19:00", "07:30")),
    ("move the 2pm call to 3pm", None),            # two times, not a range
    ("meet 2026-11-13 2pm", None),
])
def test_a_time_range_stated_in_a_message(say, stated):
    assert range_the_wording_gives(say) == stated


@pytest.mark.parametrize("title, said, named", [
    ("guitar lesson with Leo", "and Leo has guitar on Thursdays 5:30 to 6:15pm", True),
    ("piano lesson with Maya", "and Leo has guitar on Thursdays 5:30 to 6:15pm", False),   # from an earlier message
    ("send investor update", "Add todo: review Q4 hiring plan", False),
    ("和王医生见面", "明天下午3点和王医生见面", True),                                          # no spaces to split on
    ("交房租", "提醒我周五交房租", True),
    ("Arzttermin", "termin beim arzt am freitag um 10", False),                              # reworded: not found
])
def test_whether_a_title_is_named_in_what_was_said(title, said, named):
    assert named_in(title, (said,)) is named


def weekly(*days, interval=1):
    return {"freq": "weekly", "interval": interval, "by_day": list(days)}


DAILY = {"freq": "daily", "interval": 1, "by_day": []}


@pytest.mark.parametrize("say, recurrence", [
    ("Schedule a pipeline review with the team every Monday at 9am", weekly("MO")),
    ("Schedule gym every Monday, Wednesday and Friday at 6am", weekly("FR", "MO", "WE")),
    ("remind me to take my pill every morning at 8", DAILY),
    ("remind me to take my pill every morning at 8", weekly("MO", "TU", "WE", "TH", "FR", "SA", "SU")),
    ("standup every weekday at 9:15", weekly("MO", "TU", "WE", "TH", "FR")),
    ("bins out every other thursday at 7pm", weekly("TH", interval=2)),
    ("weekly review at 4pm on fridays", weekly("FR")),
    ("lunch with Sam on friday at noon", None),            # no repeat asked for, none proposed
    ("yoga on tuesdays and thursdays at 7am", weekly("TU", "TH")),     # "tuesdays" asks for a repeat
    ("明天下午3点开会", weekly("FR")),                        # no day word this can read: not checked
])
def test_a_repeat_that_agrees_with_the_message_passes(say, recurrence):
    assert repeat_problem(say, recurrence) is None


@pytest.mark.parametrize("say, recurrence, clue", [
    ("Schedule a pipeline review with the team every Monday at 9am", None, "repeat"),
    ("Schedule gym every Monday, Wednesday and Friday at 6am", weekly("MO", "WE"), "FR"),
    ("Add a weekly 1:1 with Sara every Wednesday at 10am", weekly("TH"), "WE"),
    ("remind me to take my pill every morning at 8", weekly("MO"), "every day"),
    ("standup every weekday at 9:15", DAILY, "MO"),
    ("bins out every other thursday at 7pm", weekly("TH"), "other"),
    # Days are named but no repeat is asked for: a repeat would be invented.
    ("lunch with Sam on friday at noon", weekly("FR"), "does not ask"),
    ("on call sat sun 9am-5pm", weekly("SA", "SU"), "one event for each day"),
])
def test_a_repeat_that_contradicts_the_message_is_explained(say, recurrence, clue):
    assert clue in repeat_problem(say, recurrence)


@pytest.mark.parametrize("say, could", [
    ("delivery tues 10:30 the flour guy", {"10:30", "22:30"}),          # no am or pm: either half of the day
    ("café drop wed 7am croissants to lantern", {"07:00"}),             # am is said: the evening is not offered
    ("mon 830 pipeline call", {"08:30", "20:30"}),
    ("mon 545pm comets practice", {"17:45"}),
    ("thu 17:45 comets practice field 3", {"17:45", "03:00", "15:00"}),  # 24-hour; and a bare 3 may be an hour
    ("meet Chris monday at 8", {"08:00", "20:00"}),
    ("block thesis time wed 11-2:30 and 4-6", {"11:00", "23:00", "02:30", "14:30", "04:00", "16:00", "06:00", "18:00"}),
    ("journal club thu noon", {"12:00"}),
    ("remind me pay the flour guy before friday", set()),
    ("fix figs 3.4 + 3.5 in R", set()),                                 # figure numbers are not clock times
    ("logo v2 due 2026-11-16", set()),                                  # nor is part of a word, or a date
])
def test_the_clock_times_some_words_could_mean(say, could):
    assert clocks_the_wording_could_mean(say) == could


@pytest.mark.parametrize("say, day", [
    ("figs 3.4/3.5 due wed", date(2026, 11, 18)),       # not the 4th of March
    ("figs due wed 12/9 5pm", date(2026, 12, 9)),
    ("version 2.1/2 is out, review it friday", date(2026, 11, 13)),
])
def test_a_slash_between_decimals_is_not_a_date(say, day):
    assert dates_the_wording_allows(say, THURSDAY) == {day}


def test_an_items_own_part_of_the_message_is_believed_only_if_it_is_the_users_words_and_its_alone():
    message = ("delivery tues 10:30 the flour guy. café drop wed 7am croissants to lantern.",)
    assert own_parts(["delivery tues 10:30 the flour guy", "café drop wed 7am"], message) == [
        "delivery tues 10:30 the flour guy", "café drop wed 7am"]
    assert own_parts(["Delivery TUES 10:30", "the cafe drop on wednesday morning"], message) == ["Delivery TUES 10:30", ""]
    assert own_parts(["café drop wed 7am", "café drop wed 7am"], message) == ["", ""]              # claimed twice
    assert own_parts([message[0], "café drop wed 7am"], message) == ["", "café drop wed 7am"]      # all of it
    assert own_parts(["", "  "], message) == ["", ""]
