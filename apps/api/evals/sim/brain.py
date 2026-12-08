"""
The model that plays a user. It writes their life once, then plans each session,
picks each step and writes the diary entry. Kairo never sees its prompts or its
notes, only the messages it chooses to send.
"""
from __future__ import annotations

import json
from typing import Protocol, TypeVar

from pydantic import BaseModel

from evals.sim.archetypes import Archetype
from evals.sim.models import Action, Diary, Life, SessionPlan
from kairo.core.llm_env import build_llm

M = TypeVar("M", bound=BaseModel)

# What fills a week, so lives differ in content. Behaviour comes from the archetype.
LIFE_SEEDS = [
    "works rotating hospital shifts and shares custody of a child",
    "runs a small bakery and does the books on Sundays",
    "graduate student with a thesis deadline, a part-time TA job and a long-distance partner",
    "sales manager who travels two days a week and coaches a kids' soccer team",
    "retired teacher who volunteers, babysits grandchildren and has many medical appointments",
    "freelance video editor with four clients and irregular hours",
    "new parent back at work after leave, juggling daycare pickups",
    "software engineer on call one week in four, training for a half marathon",
    "caregiver for an elderly parent while working an office job",
    "high-school music teacher who gives private lessons in the evenings",
    "startup founder fundraising, with investor meetings and hiring interviews",
    "office manager who organises the team's events, supplies and visitors",
    "nursing student with clinical placements and a weekend retail job",
    "real-estate agent with showings at short notice and two dogs",
    "PhD researcher abroad, working across time zones with collaborators back home",
    "restaurant line cook with late shifts who is learning to code on the side",
    "accountant in tax season with long days and a gym habit to keep",
    "high-school student with exams, a part-time job and band practice",
]


class Brain(Protocol):
    def life(self, archetype: Archetype, seed: str, start_weekday: str) -> Life: ...
    def plan(self, context: str) -> SessionPlan: ...
    def act(self, context: str) -> Action: ...
    def diary(self, context: str) -> Diary: ...


def _persona(archetype: Archetype) -> str:
    return (
        "You are role-playing a real person using Kairo, a personal-manager chat app that keeps your "
        "calendar, tasks, habits and notes. Kairo asks you to approve some changes with an approval card "
        "that has Approve and Reject buttons. Stay in character; you are the user, not an assistant.\n\n"
        f"How you use apps ({archetype.name}): {archetype.behaviour}\n"
        f"Approval cards: {archetype.approvals}\n"
    )


class LLMBrain:
    def __init__(self, model: str, base_url: str | None = None) -> None:
        provider, _, name = model.partition(":")
        if not name:
            raise ValueError("model is provider:name, e.g. anthropic:<model> or openai:<model>")
        self.model = model
        llm = build_llm(provider, name, None, base_url, counted=False)   # it plays a user; it is not Kairo's model
        # Current Claude models reject a forced tool call, which LangChain's default structured output
        # uses; native structured outputs (json_schema) work on all of them. Playing a user is chat,
        # so low effort keeps thinking short; room in max_tokens so thinking never cuts the JSON off.
        self._anthropic = provider == "anthropic"
        self._llm = llm.model_copy(update={"effort": "low", "max_tokens": 16000}) if self._anthropic else llm

    def _ask(self, schema: type[M], system: str, user: str) -> M:
        structured = (self._llm.with_structured_output(schema, method="json_schema") if self._anthropic
                      else self._llm.with_structured_output(schema))
        result = structured.invoke([("system", system), ("human", user)])
        return result if isinstance(result, schema) else schema.model_validate(result)

    def life(self, archetype: Archetype, seed: str, start_weekday: str) -> Life:
        system = ("You write realistic, specific lives for people who will use a personal-manager app for "
                  "a week. Invent names of people and places; use no real person's details.")
        user = (f"Write the life of someone who {seed}. The week starts on a {start_weekday}.\n"
                f"Their texting style should fit this way of using apps: {archetype.behaviour}\n"
                "Give concrete commitments with weekdays and times, real-sounding todos, and surprises "
                "that will change their plans on specific days of the week.")
        return self._ask(Life, system, user)

    def plan(self, context: str) -> SessionPlan:
        return self._ask(SessionPlan, context, "You just opened Kairo. What do you want to get done now? "
                         "Pick goals from your life and today's situation; often just one.")

    def act(self, context: str) -> Action:
        return self._ask(Action, context, "What do you do next? Write messages in your own texting style. "
                         "Leave when your goals are done, when you give up, or when you have had enough.")

    def diary(self, context: str) -> Diary:
        return self._ask(Diary, context, "You closed the app. Write your private diary entry about this "
                         "session, honestly, including anything that annoyed or confused you.")


def persona_context(archetype: Archetype, life: Life, now: str, day: int, history: list[dict]) -> str:
    """The system context for every call in a session: who the user is and what has happened so far.

    Surprises appear on their day, not before: the user does not know what is coming.
    """
    known = life.model_copy(update={"surprises": [s for s in life.surprises if s.day <= day]})
    past = "\n".join(f"- {h['date']}: {h['summary']}" for h in history[-5:]) or "- (first time using Kairo)"
    return (
        _persona(archetype)
        + "\nYour life (surprises are listed from the day they happened):\n"
        + f"{json.dumps(known.model_dump(), ensure_ascii=False, indent=1)}\n"
        + f"\nIt is now {now}, day {day} of your week.\nYour earlier sessions:\n{past}\n"
    )
