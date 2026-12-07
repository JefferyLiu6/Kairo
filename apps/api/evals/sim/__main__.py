"""
Run simulated users against the online Kairo.

    python -m evals.sim init    --name week1 --accounts ~/sim-accounts.json \
                                --base-url https://api.example.com --model anthropic:<model>
    python -m evals.sim session --name week1 --chance 0.6 --jitter-minutes 40
    python -m evals.sim report  --name week1
    python -m evals.sim transcripts --name week1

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
            played = run_sessions(run, LLMBrain(settings["model"], settings.get("model_base_url")),
                                  chance=args.chance,
                                  jitter_minutes=args.jitter_minutes, only=args.user)
            print(f"sessions: {', '.join(played) or 'none'}", file=sys.stderr)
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
