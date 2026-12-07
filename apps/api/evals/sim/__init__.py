"""
Simulated users who use the online Kairo the way people do, for analysing the product afterwards.

    python -m evals.sim init    --accounts ~/sim-accounts.json --base-url https://api.example.com \
                                --model anthropic:<model> --name week1
    python -m evals.sim session --name week1 [--chance 0.6] [--jitter-minutes 40]
    python -m evals.sim report  --name week1

Each simulated user is a sim account (made on the server with
`python -m kairo.api.sim_accounts`), a behaviour archetype (how they use Kairo)
and a life (what they need from it: their week, tasks and surprises), generated
once by `init`. A scheduler runs `session` a few times a day for a week; each
run, every user drops in with probability `--chance`, the way people open an
app when they need it.

A session: the user looks at what Kairo shows (upcoming, tasks, approvals),
plans what to do, then talks to Kairo through the same stream and approval
messages as the web app, writing down before each message what they mean and
what they expect. At the end they write a diary entry: what worked, what was
frustrating, whether they would come back.

Everything goes to artifacts/sim/<name>/events.jsonl. Because each message
carries the user's real intent, the report can say how often an intent was met,
not only what was said. Simulated users are patient and articulate, so use the
results to find friction and bugs, not to estimate satisfaction or retention.

Modules: archetypes (the six behaviours), models (lives, plans, actions,
diaries), client (the HTTP client), brain (the model playing the user), run
(init and sessions), report (the summary).
"""
