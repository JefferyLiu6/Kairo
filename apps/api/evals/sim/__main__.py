"""
Run simulated users against the online Kairo.

    python -m evals.sim init    --name week1 --accounts ~/sim-accounts.json \
                                --base-url https://api.example.com --model anthropic:<model>
    python -m evals.sim session --name week1 --chance 0.6 --jitter-minutes 40
    python -m evals.sim report  --name week1
    python -m evals.sim transcripts --name week1

A compressed week against a local Kairo (see evals/sim/local.py):

    python -m evals.sim init-local --name local1 --lives-from week1 \
                                   --model anthropic:<model> --kairo-model openai:gpt-4o-mini
    python -m evals.sim week --name local1 [--trace]

`init` writes each user's life (one model call per user). `session` is what a
scheduler runs a few times a day. The model playing users is `provider:name`
(anthropic, openai or ollama) and reads that provider's key from the
environment; pick a different model family from the one Kairo runs on.
"""
from __future__ import annotations

import argparse
import json
import sys

from dotenv import load_dotenv

from evals.paths import API_ROOT
from evals.sim.brain import LLMBrain
from evals.sim.report import render, summarize
from evals.sim.local import DEFAULT_SLOTS, init_local, run_week
from evals.sim.run import Run, RunError, init_run, run_sessions
from evals.sim.transcripts import lives_of, render_transcripts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.sim", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="create a run: give each sim account an archetype and a life")
    init.add_argument("--name", required=True)
    init.add_argument("--accounts", required=True, help="the output of `python -m kairo.api.sim_accounts create`")
    init.add_argument("--base-url", required=True, help="the API's address, e.g. https://api.example.com")
    init.add_argument("--model", required=True, help="provider:name of the model that plays the users")
    init.add_argument("--model-base-url", help="for an OpenAI-compatible or Ollama server other than the default")
    init.add_argument("--timezone", default="America/Toronto")
    init.add_argument("--count", type=int, help="use only the first N accounts")
    session = commands.add_parser("session", help="let each user drop in, with some probability")
    session.add_argument("--name", required=True)
    session.add_argument("--chance", type=float, default=0.6, help="probability that each user opens Kairo now")
    session.add_argument("--jitter-minutes", type=float, default=0.0, help="spread the users over this many minutes")
    session.add_argument("--user", action="append", help="only this user, e.g. sim-03 (repeatable)")
    report = commands.add_parser("report", help="write report.md for a run")
    report.add_argument("--name", required=True)
    report.add_argument("--json", action="store_true", help="print the numbers as JSON instead")
    transcripts = commands.add_parser("transcripts", help="write transcripts.html: every session as a conversation")
    transcripts.add_argument("--name", required=True)
    local = commands.add_parser("init-local", help="create a run against a local Kairo, with an existing run's users")
    local.add_argument("--name", required=True)
    local.add_argument("--lives-from", required=True, help="the run whose users and lives to reuse")
    local.add_argument("--model", required=True, help="provider:name of the model that plays the users")
    local.add_argument("--kairo-model", required=True, help="provider:name Kairo runs on, as in production")
    week = commands.add_parser("week", help="play a local run's week, every slot of every day, now")
    week.add_argument("--name", required=True)
    week.add_argument("--days", type=int, default=7)
    week.add_argument("--slots", default=",".join(DEFAULT_SLOTS), help="times of day users may drop in")
    week.add_argument("--chance", type=float, default=0.6, help="probability that each user opens Kairo in a slot")
    week.add_argument("--trace", action="store_true",
                      help="send every model call, with its text, to the LangSmith project kairo-sim-<name>")
    args = parser.parse_args(argv)

    load_dotenv(API_ROOT / ".env", override=False)
    run = Run(args.name)
    try:
        if args.command == "init":
            users = init_run(run, accounts_path=args.accounts, base_url=args.base_url, model=args.model,
                             timezone=args.timezone, brain=LLMBrain(args.model, args.model_base_url),
                             count=args.count, model_base_url=args.model_base_url)
            for user in users:
                print(f"{user.id}  {user.archetype.key:<12} {user.life.first_name}: {user.life.situation}")
            print(f"run written to {run.dir}", file=sys.stderr)
        elif args.command == "session":
            if not 0 <= args.chance <= 1:
                parser.error("--chance is between 0 and 1")
            settings = run.settings
            if settings.get("base_url") == "local":
                parser.error(f"{args.name} is a local run; play it with `week`")
            with run.lock():
                played = run_sessions(run, LLMBrain(settings["model"], settings.get("model_base_url")),
                                      chance=args.chance, jitter_minutes=args.jitter_minutes, only=args.user)
            print(f"sessions: {', '.join(played) or 'none'}", file=sys.stderr)
        elif args.command == "init-local":
            count = init_local(run, lives_from=Run(args.lives_from), model=args.model, kairo_model=args.kairo_model)
            print(f"local run {args.name}: {count} users, accounts in its kairo-data folder", file=sys.stderr)
        elif args.command == "week":
            if not 0 <= args.chance <= 1:
                parser.error("--chance is between 0 and 1")
            settings = run.settings
            brain = LLMBrain(settings["model"], settings.get("model_base_url"))  # takes its key before Kairo's are set

            def progress(day: int, slot: str, played: list[str]) -> None:
                print(f"  day {day} {slot}: {', '.join(played) or 'nobody'}", file=sys.stderr, flush=True)

            with run.lock():
                slots = run_week(run, brain, days=args.days, slots=tuple(args.slots.split(",")),
                                 chance=args.chance, on_slot=progress,
                                 trace=f"kairo-sim-{args.name}" if args.trace else None)
            print(f"played {slots} slot(s); `report` and `transcripts` show the results", file=sys.stderr)
        elif args.command == "transcripts":
            path = run.dir / "transcripts.html"
            path.write_text(render_transcripts(run.read(), args.name, lives_of(run.users())), encoding="utf-8")
            print(f"transcripts written to {path}", file=sys.stderr)
        else:
            summary = summarize(run.read())
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, indent=1))
            else:
                (run.dir / "report.md").write_text(render(summary), encoding="utf-8")
                print(f"report written to {run.dir / 'report.md'}", file=sys.stderr)
    except (RunError, ValueError) as exc:  # a bad run name, accounts file or model spec
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
