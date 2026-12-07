"""
A first look at a run: numbers by archetype, then what users wrote in their diaries.

It is a starting point for analysis, not the analysis. Everything it counts is
in events.jsonl, where each message sits next to the intent behind it, what the
user expected and what Kairo replied.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from statistics import mean, median
from typing import Any, Iterable

from evals.sim.archetypes import ARCHETYPES


def _p90(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))] if ordered else 0.0


def summarize(events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "users": set(), "sessions": 0, "messages": 0, "errors": 0, "out_of_credits": 0, "seconds": [],
        "cards_shown": 0, "approved": 0, "rejected": 0, "goals": Counter(), "trust": [], "would_return": [],
        "sim_errors": 0,
    })
    friction: list[dict[str, Any]] = []
    for e in events:
        if not e.get("session"):
            continue  # run bookkeeping, such as a finished slot of a local week
        group = groups[e.get("archetype", "?")]
        kind = e.get("type")
        group["users"].add(e.get("user"))
        if kind == "session_start":
            group["sessions"] += 1
        elif kind == "reply":
            group["messages"] += 1
            group["seconds"].append(e.get("seconds") or 0.0)
            group["cards_shown"] += len(e.get("cards") or [])
            group["approved"] += e.get("kind") == "approve"
            group["rejected"] += e.get("kind") == "reject"
            if e.get("status") == 402:
                group["out_of_credits"] += 1
            elif e.get("error"):
                group["errors"] += 1
        elif kind == "diary":
            diary = e["diary"]
            group["goals"].update(g["outcome"] for g in diary["goals"])
            group["trust"].append(diary["trust"])
            group["would_return"].append(diary["would_return"])
            for item in diary.get("friction", []):
                friction.append({"user": e["user"], "archetype": e["archetype"], "date": e["date"],
                                 "session": e["session"], "text": item})
        elif kind == "sim_error":
            group["sim_errors"] += 1
    rows = {}
    for key, g in groups.items():
        goals = sum(g["goals"].values())
        rows[key] = {
            "users": len(g["users"]), "sessions": g["sessions"], "messages": g["messages"],
            "errors": g["errors"], "out_of_credits": g["out_of_credits"], "sim_errors": g["sim_errors"],
            "median_seconds": round(median(g["seconds"]), 1) if g["seconds"] else 0.0,
            "p90_seconds": round(_p90(g["seconds"]), 1),
            "cards_shown": g["cards_shown"], "approved": g["approved"], "rejected": g["rejected"],
            "goals": goals, "goals_done": g["goals"]["done"], "goals_partly": g["goals"]["partly"],
            "goals_not_done": g["goals"]["not_done"], "goals_unsure": g["goals"]["unsure"],
            "trust": round(mean(g["trust"]), 2) if g["trust"] else None,
            "would_return": round(mean(g["would_return"]), 2) if g["would_return"] else None,
        }
    return {"by_archetype": rows, "friction": friction}


def render(summary: dict[str, Any]) -> str:
    rows = summary["by_archetype"]
    lines = ["# Simulated users: first look", "",
             "Simulated users are more patient and articulate than people; read this for friction and bugs, "
             "not for satisfaction or retention.", "",
             "| Archetype | Users | Sessions | Msgs | Errors | 402s | Median s | p90 s | Cards | Approved | "
             "Rejected | Goals done | Partly | Not done | Unsure | Trust | Return |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for key in [k for k in ARCHETYPES if k in rows] + [k for k in rows if k not in ARCHETYPES]:
        r = rows[key]
        name = ARCHETYPES[key].name if key in ARCHETYPES else key
        lines.append(f"| {name} | {r['users']} | {r['sessions']} | {r['messages']} | {r['errors']} | "
                     f"{r['out_of_credits']} | {r['median_seconds']} | {r['p90_seconds']} | {r['cards_shown']} | "
                     f"{r['approved']} | {r['rejected']} | {r['goals_done']}/{r['goals']} | {r['goals_partly']} | "
                     f"{r['goals_not_done']} | {r['goals_unsure']} | {r['trust']} | {r['would_return']} |")
    if any(r["sim_errors"] for r in rows.values()):
        lines += ["", f"Sessions the simulator itself broke off: {sum(r['sim_errors'] for r in rows.values())} "
                      "(see `sim_error` events)."]
    lines += ["", "## Friction, in the users' words", ""]
    for item in summary["friction"]:
        lines.append(f"- **{item['user']}** ({item['archetype']}, {item['date']}, session {item['session']}): "
                     f"{item['text']}")
    if not summary["friction"]:
        lines.append("- (none yet)")
    return "\n".join(lines) + "\n"
