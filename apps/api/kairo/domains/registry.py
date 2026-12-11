"""
The tool registry: one `ToolSpec` per tool, grouped into domains.

Everything a model is shown about a tool comes from its spec: the name, the
description (the argument model's docstring) and the strict argument schema.
A tool never writes. A `propose` tool turns its arguments into typed commands
(`PMAction`) that the gate checks and executes; a `read` tool returns text for
the user; a `lookup` tool returns text for the agent that called it, which then
calls another tool with what it learned (look, then act). An agent may make
`max_calls` model calls in a turn, so it cannot look things up forever.

A domain runs one of two ways:

    inline   its tools are given to the coordinator, which calls them itself
    agent    the coordinator hands the message to the domain's own agent, which has
             its own prompt, its own tools and its own view of the domain's store

Moving a domain between the two is a change to its spec, not to the graph. One
agent domain is the catch-all: a message no other domain can place goes to it.

`Registry.register` refuses an incomplete domain, so a tool cannot exist
without the parts that make it safe to call.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Literal, Optional, Union

from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel

from kairo.core.domain.types import PMAction
from kairo.core.prompt import Prompt, PromptTemplate

_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]*")


@dataclass(frozen=True)
class ToolContext:
    """What a tool may know about the turn it is called in."""

    user_id: str
    thread_id: str
    data_dir: str
    now: datetime
    message: str = ""               # the user's message, for checks against its own wording
    vault_dir: Optional[str] = None
    request: str = ""               # the earlier message this one answers a question about, if it does

    def wordings(self) -> tuple[str, ...]:
        """The texts a proposal is checked against: this message first, then the request it completes."""
        return tuple(text for text in (self.message, self.request) if text)


@dataclass(frozen=True)
class Answer:
    """What to tell the user when a tool cannot or need not act."""

    text: str
    asks: bool = False              # the text is a question the user is expected to answer
    topic: str = ""                 # what the question is about, for the open-question record
    elsewhere: bool = False         # nothing in this domain matched; the request may belong to another one


class NotThisDomain(str):
    """A check's verdict that the request belongs elsewhere. The text says why, and `to` names the
    domain it belongs to if that is known; if the model does not hand it off itself, the graph does."""

    to: str

    def __new__(cls, text: str, to: str = "") -> "NotThisDomain":
        verdict = super().__new__(cls, text)
        verdict.to = to
        return verdict


@dataclass(frozen=True)
class Proposed:
    """Typed commands, plus anything the user should be told alongside them (a clash, a default taken)."""

    actions: list[PMAction]
    notes: tuple[str, ...] = ()


Proposal = Union[list[PMAction], Proposed, Answer]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    kind: Literal["read", "lookup", "propose"]
    args: type[BaseModel]                                   # the model-facing arguments; its docstring is the description
    examples: tuple[str, ...] = ()                          # messages this tool should be called for
    check: Optional[Callable[[Any, ToolContext], Optional[str]]] = None   # why the arguments must be redone, if so
    propose: Optional[Callable[[Any, ToolContext], Proposal]] = None      # arguments -> typed commands, or an answer
    # arguments -> text (read: for the user; lookup: for the agent). A lookup that cannot be run
    # gives an Answer instead: the user is told that, and the agent is not asked again.
    read: Optional[Callable[[Any, ToolContext], Union[str, Answer]]] = None

    @property
    def description(self) -> str:
        return " ".join((self.args.__doc__ or "").split())

    def schema(self) -> dict[str, Any]:
        """The tool as a strict function definition: the model cannot omit a field or change its type."""
        tool = convert_to_openai_tool(self.args, strict=True)
        tool["function"]["name"] = self.name
        tool["function"]["description"] = self.description
        return tool


@dataclass(frozen=True)
class DomainSpec:
    name: str
    summary: str                                            # one line, shown to the coordinator for routing
    tools: tuple[ToolSpec, ...] = ()
    mode: Literal["inline", "agent"] = "inline"
    catch_all: bool = False                                 # agent only: takes whatever no other domain can place
    prompt: Optional[PromptTemplate] = None                 # agent only: what its model is told ($clock, $context, $open_question)
    context: Optional[Callable[[ToolContext], str]] = None  # the domain's store, as whoever calls its tools is shown it
    guidance: Optional[Prompt] = None                       # inline only: when and how the coordinator uses its tools
    restate: str = "Could you say “{message}” another way?"  # what to ask when a proposal could not be made right
    max_calls: int = 3                                      # agent only: model calls in one turn, lookups included
    # agent only: why a question the agent wants to put to the user should not be asked, if so
    check_question: Optional[Callable[[str, ToolContext], Optional[str]]] = None

    def bundle(self) -> str:
        """One version for everything this domain's agent is told: its prompt and its tool definitions."""
        shown = (self.prompt.version if self.prompt else "") + json.dumps([t.schema() for t in self.tools], sort_keys=True)
        return hashlib.sha256(shown.encode("utf-8")).hexdigest()[:8]


def _optional_fields(schema: Any) -> list[str]:
    """The fields of a tool's argument schema, at any depth, that are not listed as required."""
    found: list[str] = []
    if isinstance(schema, dict):
        if isinstance(schema.get("properties"), dict):
            found += [name for name in schema["properties"] if name not in schema.get("required", [])]
        for value in schema.values():
            found += _optional_fields(value)
    elif isinstance(schema, list):
        for value in schema:
            found += _optional_fields(value)
    return found


class Registry:
    def __init__(self) -> None:
        self._domains: dict[str, DomainSpec] = {}
        self._tools: dict[str, ToolSpec] = {}

    def register(self, domain: DomainSpec) -> None:
        """Add a domain. Raises ValueError, naming the gap, if any part of it is missing."""
        if domain.name in self._domains:
            raise ValueError(f"domain {domain.name!r} is already registered")
        if domain.mode in ("inline", "agent") and not domain.tools:
            raise ValueError(f"{domain.mode} domain {domain.name!r} has no tools")
        if domain.mode == "inline" and domain.guidance is None:
            raise ValueError(f"inline domain {domain.name!r} needs guidance for the coordinator")
        if domain.mode == "agent" and domain.prompt is None:
            raise ValueError(f"agent domain {domain.name!r} needs a prompt")
        if domain.catch_all and (domain.mode != "agent" or self.fallback() is not None):
            raise ValueError(f"domain {domain.name!r}: there is one catch-all domain, and it is an agent")
        seen: set[str] = set()
        for tool in domain.tools:
            if not _TOOL_NAME.fullmatch(tool.name):
                raise ValueError(f"tool name {tool.name!r} must be lower_snake_case")
            if tool.name in seen or tool.name in self._tools:
                raise ValueError(f"tool {tool.name!r} is registered more than once")
            seen.add(tool.name)
            if not tool.description:
                raise ValueError(f"tool {tool.name!r} needs a description (the docstring of its arguments)")
            if tool.kind == "propose" and tool.propose is None:
                raise ValueError(f"tool {tool.name!r} must say what it proposes (propose=...)")
            if tool.kind == "propose" and not tool.examples:
                raise ValueError(f"tool {tool.name!r} needs at least one example message")
            if tool.kind in ("read", "lookup") and tool.read is None:
                raise ValueError(f"tool {tool.name!r} must say what it reads (read=...)")
            schema = tool.schema()  # fails here, not in front of a user, if the arguments cannot be made strict
            optional = _optional_fields(schema["function"]["parameters"])
            if optional:
                # A strict function has to list every field as required, or the provider refuses the
                # whole request. A field with a default is left out of that list without a word.
                raise ValueError(f"tool {tool.name!r}: {', '.join(optional)} has a default; give every field "
                                 "with no default, and let the model send null or an empty value")
        self._domains[domain.name] = domain
        self._tools.update({tool.name: tool for tool in domain.tools})

    def tool(self, name: str) -> ToolSpec:
        try:
            return self._tools[name]
        except KeyError:
            raise ValueError(f"unknown tool {name!r}") from None

    def inline_domains(self) -> list[DomainSpec]:
        return [domain for domain in self._domains.values() if domain.mode == "inline"]

    def inline_tools(self) -> list[ToolSpec]:
        return [tool for domain in self._domains.values() if domain.mode == "inline" for tool in domain.tools]

    def agent_domains(self) -> list[DomainSpec]:
        return [domain for domain in self._domains.values() if domain.mode == "agent"]

    def hand_off_domains(self) -> list[DomainSpec]:
        """Every domain the coordinator can hand a message to: the agents, the catch-all last."""
        return sorted(self.agent_domains(), key=lambda domain: domain.catch_all)

    def fallback(self) -> Optional[DomainSpec]:
        """The catch-all domain, if one is registered."""
        return next((domain for domain in self._domains.values() if domain.catch_all), None)

    def domain(self, name: str) -> Optional[DomainSpec]:
        return self._domains.get(name)

    def domain_of(self, tool_name: str) -> Optional[DomainSpec]:
        return next((d for d in self._domains.values() if any(t.name == tool_name for t in d.tools)), None)

    def routing_lines(self) -> str:
        """One line per domain the coordinator can hand off to."""
        return "\n".join(f"- {domain.name}: {domain.summary}" for domain in self.hand_off_domains())

    def fingerprint(self) -> str:
        """Short hash of everything a model is shown about the tools and domains.

        Rewording a description or renaming an argument changes it, the same way editing a
        prompt changes the prompt's version.
        """
        shown = {
            "tools": [tool.schema() for tool in self._tools.values()],
            "domains": [(d.name, d.summary, d.mode) for d in self._domains.values()],
        }
        return hashlib.sha256(json.dumps(shown, sort_keys=True).encode("utf-8")).hexdigest()[:8]
