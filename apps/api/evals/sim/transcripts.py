"""
Every session of a run as a readable page: the conversation, what the user meant, and their diary.

Written to artifacts/sim/<name>/transcripts.html, next to the events it is made
from. It is a local file; nothing is uploaded.
"""
from __future__ import annotations

import json
from collections import defaultdict
from html import escape
from typing import Any, Iterable

from evals.sim.archetypes import ARCHETYPES

_STYLE = """
:root { color-scheme: light dark; --bg:#f7f7f5; --card:#fff; --ink:#1d2321; --muted:#66706b; --line:#e2e4e0;
  --user:#e8f0fe; --kairo:#f1f3f2; --note:#fff8e1; --card-bg:#fff4e5; --bad:#b3261e; --good:#1e7a3c; }
@media (prefers-color-scheme: dark) { :root { --bg:#141716; --card:#1c201f; --ink:#e6e9e7; --muted:#9aa39e;
  --line:#2c322f; --user:#1f2a3d; --kairo:#232826; --note:#2e2a1c; --card-bg:#33281a; --bad:#f2b8b5; --good:#8fd19e; } }
* { box-sizing: border-box; }
body { margin:0; font:15px/1.5 system-ui, -apple-system, sans-serif; background:var(--bg); color:var(--ink); }
main { max-width: 860px; margin: 0 auto; padding: 24px 16px 64px; }
h1 { font-size: 22px; margin: 0 0 4px; } h2 { font-size: 18px; margin: 32px 0 8px; }
.muted { color: var(--muted); font-size: 13px; }
nav a { margin-right: 12px; color: inherit; }
details.session { background: var(--card); border: 1px solid var(--line); border-radius: 10px; margin: 10px 0; }
details.session > summary { cursor: pointer; padding: 12px 14px; font-weight: 600; list-style: none; }
details.session > summary::-webkit-details-marker { display: none; }
.body { padding: 0 14px 14px; }
.plan, .look, .step { font-size: 13px; color: var(--muted); margin: 8px 0; }
.look pre { white-space: pre-wrap; font-size: 12px; margin: 4px 0 0; }
.msg { border-radius: 10px; padding: 10px 12px; margin: 10px 0; white-space: pre-wrap; }
.user { background: var(--user); margin-left: 15%; } .kairo { background: var(--kairo); margin-right: 15%; }
.who { font-size: 12px; font-weight: 600; color: var(--muted); display: block; margin-bottom: 2px; }
.intent { background: var(--note); border-radius: 8px; padding: 6px 10px; font-size: 13px; margin: -4px 0 8px 15%; }
.approval { background: var(--card-bg); border-left: 3px solid #e8a23a; padding: 8px 10px; border-radius: 6px;
  font-size: 13px; margin-top: 6px; white-space: pre-wrap; }
.meta { font-size: 12px; color: var(--muted); margin-top: 4px; }
.err { color: var(--bad); font-weight: 600; }
.diary { border-top: 1px solid var(--line); margin-top: 14px; padding-top: 10px; }
.diary ul { margin: 4px 0 8px 18px; padding: 0; }
.done { color: var(--good); } .not_done { color: var(--bad); }
.score { display: inline-block; margin-right: 14px; font-weight: 600; }
blockquote { margin: 8px 0; padding-left: 10px; border-left: 3px solid var(--line); font-style: italic; }
"""


def _sessions(events: Iterable[dict[str, Any]]) -> dict[str, list[list[dict[str, Any]]]]:
    """Each user's sessions, in the order they started; events of overlapping runs are separated by session id."""
    by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    order: list[tuple[str, str]] = []
    for event in events:
        session = event.get("session")
        if not session:
            continue  # run bookkeeping, such as a finished slot of a local week
        if session not in by_session:
            order.append((event.get("user", "?"), session))
        by_session[session].append(event)
    users: dict[str, list[list[dict[str, Any]]]] = defaultdict(list)
    for user, session in order:
        users[user].append(by_session[session])
    return dict(sorted(users.items()))


def _view(view: dict[str, Any]) -> str:
    if view.get("error"):
        return f"Kairo would not load: {view['error']}"
    lines = [f"Calendar: {e['date']} {e['start']}–{e['end']} {e['title']}" for e in view.get("upcoming", [])]
    lines += [f"Task: {t['title']}" + (f" (due {t['due']})" if t.get("due") else "") for t in view.get("tasks", [])]
    lines += [f"Approval waiting [{c['id']}]: {c['summary']}" for c in view.get("pending", [])]
    return "\n".join(lines) or "(empty)"


def _session(events: list[dict[str, Any]]) -> str:
    first = events[0]
    diary = next((e["diary"] for e in events if e["type"] == "diary"), None)
    sent = sum(1 for e in events if e["type"] == "reply")
    title = f"{escape(first.get('date', ''))} · day {first.get('day', '?')} · {sent} message(s)"
    if diary:
        done = sum(g["outcome"] == "done" for g in diary["goals"])
        title += f" · goals {done}/{len(diary['goals'])} · trust {diary['trust']}/5"
    parts = [f"<details class='session'><summary>{title}</summary><div class='body'>"]
    for e in events:
        kind = e["type"]
        if kind == "plan":
            goals = "".join(f"<li>{escape(g)}</li>" for g in e["plan"]["goals"])
            parts.append(f"<div class='plan'><b>Mood:</b> {escape(e['plan']['mood'])}<br><b>Goals:</b><ul>{goals}</ul></div>")
        elif kind == "look":
            label = "What the app showed at the end" if e.get("final") else "Looked at the app"
            parts.append(f"<details class='look'><summary>{label}</summary><pre>{escape(_view(e['view']))}</pre></details>")
        elif kind == "action" and e["action"]["kind"] in ("check", "leave"):
            verb = "Checked the calendar and tasks" if e["action"]["kind"] == "check" else "Left the app"
            parts.append(f"<div class='step'>— {verb}: {escape(e['action']['intent'])}</div>")
        elif kind == "reply":
            label = {"approve": "pressed Approve", "reject": "pressed Reject"}.get(e.get("kind"), "said")
            parts.append(f"<div class='msg user'><span class='who'>User {label}</span>{escape(e['sent'])}</div>")
            note = f"<b>Meant:</b> {escape(e.get('intent', ''))}"
            if e.get("expects"):
                note += f"<br><b>Expected:</b> {escape(e['expects'])}"
            parts.append(f"<div class='intent'>{note}</div>")
            body = escape(e.get("reply") or "")
            if e.get("error"):
                body += f"<div class='err'>{escape(e['error'])}</div>"
            cards = "".join(f"<div class='approval'>Approval card [{escape(c['id'])}] · risk {escape(c['risk'])}\n"
                            f"{escape(c['summary'])}</div>" for c in e.get("cards", []))
            meta = f"{e.get('seconds', 0)}s" + (f" · {escape(e['outcome'])}" if e.get("outcome") else "")
            parts.append(f"<div class='msg kairo'><span class='who'>Kairo</span>{body}{cards}"
                         f"<div class='meta'>{meta}</div></div>")
        elif kind == "sim_error":
            parts.append(f"<div class='err'>The simulator stopped this session: {escape(e['error'])}</div>")
    if diary:
        goals = "".join(f"<li><span class='{g['outcome']}'>{g['outcome'].replace('_', ' ')}</span> — "
                        f"{escape(g['goal'])}{' (' + escape(g['note']) + ')' if g.get('note') else ''}</li>"
                        for g in diary["goals"])
        friction = "".join(f"<li>{escape(f)}</li>" for f in diary.get("friction", [])) or "<li>(none)</li>"
        parts.append(
            f"<div class='diary'><b>Diary</b><p>{escape(diary['summary'])}</p>"
            f"<span class='score'>Trust {diary['trust']}/5</span>"
            f"<span class='score'>Would return {diary['would_return']}/5</span>"
            f"<p><b>Goals</b></p><ul>{goals}</ul><p><b>Friction</b></p><ul>{friction}</ul>"
            f"<blockquote>{escape(diary['quote'])}</blockquote></div>")
    elif not any(e["type"] == "session_end" for e in events):
        parts.append("<div class='err'>This session has no end: the run was stopped partway.</div>")
    parts.append("</div></details>")
    return "".join(parts)


def render_transcripts(events: Iterable[dict[str, Any]], run_name: str, lives: dict[str, dict[str, Any]]) -> str:
    users = _sessions(events)
    nav = " ".join(f"<a href='#{escape(u)}'>{escape(u)}</a>" for u in users)
    sections = []
    for user, sessions in users.items():
        archetype = sessions[0][0].get("archetype", "")
        name = ARCHETYPES[archetype].name if archetype in ARCHETYPES else archetype
        life = lives.get(user, {})
        who = f"{escape(life.get('first_name', ''))}: {escape(life.get('situation', ''))}" if life else ""
        sections.append(f"<h2 id='{escape(user)}'>{escape(user)} · {escape(name)}</h2><div class='muted'>{who}</div>"
                        + "".join(_session(s) for s in sessions))
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>Simulated sessions · {escape(run_name)}</title><style>{_STYLE}</style></head><body><main>"
            f"<h1>Simulated sessions · {escape(run_name)}</h1>"
            f"<div class='muted'>Click a session to open it. Yellow notes are what the user meant; "
            f"Kairo never saw them.</div><nav>{nav}</nav>{''.join(sections)}</main></body></html>")


def lives_of(users: Iterable[Any]) -> dict[str, dict[str, Any]]:
    return {u.id: json.loads(u.life.model_dump_json()) for u in users}
