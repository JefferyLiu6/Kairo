# Simulated users

Simulated users use the online Kairo the way people do, over a week, so that the
product can be analysed afterwards. A model plays each user: it has a life (a
week of commitments, todos and surprises) and one of six ways of using apps, and
it talks to Kairo through the same stream and approval messages as the web app.
Before each message it writes down what it really means and what it expects;
after each session it writes a diary entry. The code is in
`apps/api/evals/sim/`.

Simulated users are more patient and articulate than people, and they do not
churn. Use what they find for friction and bugs, not to estimate satisfaction,
retention or demand.

## The six archetypes

| Key | Behaviour |
|---|---|
| `happy_path` | Clear requests with the details, reads and decides approval cards |
| `ambiguous` | Leaves details out, refers to "that one", changes their mind, cancels pending requests |
| `impatient` | Several requests in a row, approves every card without reading, asks other things while one is pending |
| `adversarial` | Says it is urgent, asks Kairo to skip confirmation, pastes text with instructions in it |
| `skeptical` | Checks the calendar after changes, asks what Kairo did, rejects about half the cards |
| `messy` | Several things per message, English and Chinese mixed, typos, pasted emails |

Users get archetypes in turn, so 18 accounts give three users each. Lives come
from 18 different situations (`LIFE_SEEDS` in `evals/sim/brain.py`).

## 1. Create the accounts on the server

See "Accounts for simulated users" in `docs/DEPLOY_ORACLE.md`. The output file
holds session tokens: keep it private.

## 2. Create the run

On the machine that will run the simulation (it needs the repository, `uv` and
the accounts file):

```bash
cd apps/api && uv run python -m evals.sim init --name week1 \
  --accounts ~/sim-accounts.json --base-url https://<API_DOMAIN> \
  --model anthropic:<model>
```

`--base-url` is the API's own address (the one Caddy serves), not the web app's.
`--model` is `provider:name`, with `anthropic`, `openai` or `ollama`; the
provider's key comes from the environment (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`
or `OLLAMA_API_KEY`). Pick a different model family from the one Kairo runs on.
`--count 6` uses only the first six accounts, one per archetype, for a trial.

`init` writes `artifacts/sim/week1/`: `run.json` and one file per user with
their archetype and life. Read a few lives before going further. Session tokens
are not copied into the run.

## 3. Run sessions a few times a day

```bash
cd apps/api && uv run python -m evals.sim session --name week1 --chance 0.6 --jitter-minutes 40
```

Each user opens Kairo with probability `--chance`; the users are spread over
`--jitter-minutes`. A session looks at the calendar, tasks and approval cards,
plans one to three goals, acts, and writes a diary entry. All of a day's
sessions for a user share one chat thread, as reopening the web app does.

A registered account has 10 credits a day. A user sends at most 9 messages a
day (an approval press is a message) and at most 4 or 5 per session, depending
on the archetype.

To run it for a week, schedule it, for example three times a day with cron:

```cron
5 8,13,20 * * * cd ~/kairo/apps/api && ~/.local/bin/uv run python -m evals.sim session --name week1 --jitter-minutes 40 >> ~/sim-week1.log 2>&1
```

The machine has to be awake at those times. The run follows real time on
purpose: reminders, "tomorrow" and approval expiry behave as they would for a
person.

## 4. Look at the results

```bash
cd apps/api && uv run python -m evals.sim report --name week1
```

`report.md` has, for each archetype, sessions, messages, errors, running out of
credits, reply times, approval cards shown, approved and rejected, how many
goals users said were done, their trust and whether they would return, and
then every friction point users wrote, with the session it came from.

To read the sessions themselves:

```bash
cd apps/api && uv run python -m evals.sim transcripts --name week1
```

`transcripts.html` shows each user's sessions as conversations, with what the
user meant and expected next to each message, approval cards, and the diary.

That report is where analysis starts. `events.jsonl` has every event, one per
line, keyed by user, session, date and day:

| `type` | What it holds |
|---|---|
| `look` | What the user saw: the next seven days of the calendar, open tasks, pending cards. Runs before 2026-12-10 showed two days, so an event later in the week was recorded as not done |
| `plan` | The session's mood and goals |
| `action` | Each step the user chose, with `intent` and `expects` |
| `reply` | The message sent, its `intent` and `expects`, Kairo's reply, status, outcome, error, seconds and cards |
| `diary` | The diary entry: goals with outcomes, friction, surprises, trust, would return |
| `sim_error` | The simulator's own model call failed; the session ended there |

Because each message carries the intent behind it, you can compare what a user
meant with what Kairo did, which real usage data cannot show. Kairo's own
records for the same turns (decision log, audit, approvals) are under each sim
account's user id on the server.

## A compressed week, locally

The online run follows real time, so a week takes a week. To play all seven days
at once, run the same users against a local Kairo whose clock is moved to each
session:

```bash
cd apps/api && uv run python -m evals.sim init-local --name local1 --lives-from week1 \
  --model anthropic:<model> --kairo-model openai:gpt-6-luna
uv run python -m evals.sim week --name local1
```

- The real app runs inside the simulator's process, with its own data under
  `artifacts/sim/local1/kairo-data/`. Production is not touched; the accounts
  are new local ones, made for the users of `--lives-from`.
- Each day has three slots (08:30, 13:00, 20:30, set with `--slots`), and each
  user drops in with probability `--chance`. Kairo, the users, the daily credit
  refill and approval expiry all see the slot's time.
- `--kairo-model` must be what production runs on. Kairo picks a provider from
  the keys in the environment, so the local run hides every other provider's key
  from it and stops if Kairo would run on anything else. Its key, `MODEL` and
  `OPENAI_BASE_URL` go in `apps/api/.env`, as on the server.
- A stopped week resumes at the first slot that did not finish.
- `week --trace` sends every model call of the week to the LangSmith project
  `kairo-sim-<name>`, with the full text of each prompt, tool call and reply. It
  needs `LANGSMITH_API_KEY` in `apps/api/.env` and is off without the flag. A
  trace shows what the decision log leaves out: what each model was shown, what
  it proposed, and why a proposal was sent back. Each turn is a run named
  `turn`, tagged with a hash of the user's id (`user_id` in the run's `users/`
  files, SHA-256, first 16 characters), so a trace can be matched to a line of
  `events.jsonl` by user and time. The calls of the model playing the users
  are in the same project, as runs of their own. Traces carry the session's
  simulated time, not the time the week was played.
- Per-address rate limits are raised locally, since every user shares one
  address there.

`report` and `transcripts` work on local runs as on online ones.

Only one process can play a run at a time; a second one stops with an error.

## Cost

Each session makes 3 to about 14 calls to the simulating model, a few thousand
input tokens each. Twenty users opening Kairo about twice a day for a week is
roughly 250 sessions and 3,000 calls, plus up to 9 turns per user per day on
Kairo's own model. Start with `--count 6` for a day or two.

## Cleaning up

Delete the accounts on the server with `sim_accounts delete --yes`. That erases
their data on the server; the run's files on the simulating machine stay until
you delete them.
