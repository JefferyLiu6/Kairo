"""What the model playing a user produces: a life, a session plan, an action, a diary entry."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Commitment(BaseModel):
    weekday: Literal["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    time: str = Field(description="HH:MM, or 'any' if it has no fixed time")
    what: str
    recurring: bool = Field(description="true if it happens every week")


class Surprise(BaseModel):
    day: int = Field(ge=1, le=7, description="which day of the run it happens, 1 to 7")
    what: str = Field(description="something that comes up and changes plans")


class Life(BaseModel):
    """A user's situation, fixed for the run so that what they ask stays consistent."""

    first_name: str
    situation: str = Field(description="one or two sentences: who they are and what fills their week")
    texting_style: str = Field(description="how they write messages: length, punctuation, language")
    commitments: list[Commitment] = Field(min_length=3, max_length=10)
    todos: list[str] = Field(min_length=2, max_length=8, description="things they need to get done this week")
    habits: list[str] = Field(default_factory=list, max_length=3, description="habits they want to keep")
    surprises: list[Surprise] = Field(min_length=2, max_length=6)
    hopes: str = Field(description="what they hope a personal assistant would do for them")


class SessionPlan(BaseModel):
    mood: str = Field(description="a few words: how they feel opening the app right now")
    goals: list[str] = Field(min_length=1, max_length=3, description="what they want to get done in this session")


class Action(BaseModel):
    """One step. `intent` and `expects` are the user's private notes, never sent to Kairo."""

    kind: Literal["say", "approve", "reject", "check", "leave"] = Field(
        description="say: send a message; approve/reject: press the button on an approval card; "
                    "check: look at the calendar, tasks and pending approvals; leave: close the app")
    text: str = Field(default="", description="the message, for say")
    approval_id: str = Field(default="", description="the card's id, for approve or reject")
    intent: str = Field(description="what you really mean by this, concretely (day, time, item)")
    expects: str = Field(default="", description="what you expect Kairo to do or show in response")


class GoalResult(BaseModel):
    goal: str
    outcome: Literal["done", "partly", "not_done", "unsure"]
    note: str = ""


class Diary(BaseModel):
    summary: str = Field(description="two or three sentences on how the session went, in your own voice")
    goals: list[GoalResult]
    friction: list[str] = Field(default_factory=list, description="each moment that was confusing, slow or wrong")
    surprises: list[str] = Field(default_factory=list, description="anything Kairo did that you did not expect")
    trust: int = Field(ge=1, le=5, description="how much you trust Kairo with your schedule now")
    would_return: int = Field(ge=1, le=5, description="how likely you are to open Kairo again tomorrow")
    quote: str = Field(description="one sentence you would say to a friend about Kairo today")


class Card(BaseModel):
    """An approval card as the web app shows it."""

    id: str
    summary: str
    risk: str


class View(BaseModel):
    """What the user sees when they look: the app's panels, not the stores."""

    upcoming: list[dict] = Field(default_factory=list)
    tasks: list[dict] = Field(default_factory=list)
    pending: list[Card] = Field(default_factory=list)
    error: Optional[str] = None
