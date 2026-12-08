# Running Kairo: logs, errors, figures, health and alerts

What the person running Kairo can see about it, and how they hear when it breaks.
Everything here is off or empty until its setting is filled in on the server; the
settings are listed at the end.

| Question | Where the answer is |
|---|---|
| Is it up, and can chat work right now? | `/health` and `/health/ready` |
| Did the last hour go badly? | `/health/alerts`, checked every hour by a GitHub workflow that emails on failure |
| How many turns yesterday, how slow, how many errors and 402s, what did the model cost? | The operations page, `/admin` in the web app |
| What was the error and where in the code? | Sentry |
| What did the model see and say in a turn? | LangSmith |
| What did the server print? | `bash deploy/oracle/dc.sh logs -f backend` |

## Logs

The containers print to their console and Docker keeps what they print. Each
service keeps at most 5 files of 10 MB (`logging` in `docker-compose.yml` and
`deploy/oracle/compose.yml`), so the log cannot fill the server's disk. The limit
applies to a container when it is next recreated, which `deploy.sh` does.

Nothing collects the log anywhere else. The figures, errors and traces below are
what replaces reading it.

## Health

- `/health` answers `{"status": "ok"}` at once. Docker's health check and the web
  app's wake-up call use it. It says the process is up and nothing more.
- `/health/ready` answers 200 only when chat can work: the account database
  opens, the data disk has at least `HEALTH_MIN_FREE_MB` free (200 by default),
  and the model provider accepts the configured key. Otherwise it answers 503 and
  names the check that failed, for example
  `{"status": "failing", "checks": {"storage": "ok", "disk": "ok", "model": "provider rejected the key"}}`.
  The provider is asked for its model list, which costs nothing, at most once a
  minute however often the route is called.
- `/health/alerts` answers 503 when, in the last hour, there were at least
  `OPS_ALERT_ERRORS` failed requests or turns (3), at least
  `OPS_ALERT_MODEL_FAILURES` failed model calls (3), or chat turns took longer
  than `OPS_ALERT_P90_SECONDS` at the 90th percentile (30, over at least five
  turns). The reply holds counts and nothing else.

All three are public, because a monitor that cannot sign in has to read them.

## Alerts

`.github/workflows/keepalive.yml` asks `/health/ready` and `/health/alerts` every
hour. A failed run prints which check failed, and GitHub emails the repository's
owner about it. So one email covers: the server is down, the model key expired,
the disk is nearly full, requests are failing, model calls are failing, or turns
are slow. There is no secret to set up.

The check is hourly, so an alert can be up to an hour late, and a problem that
came and went inside the hour is seen only if it reached the limits above. Sentry
emails about a new error as it happens.

## The operations page

`/admin` in the web app, and `/ops/stats` behind it, show the last 7, 14 or 30
UTC days: chat turns, p50 and p90 latency, errors, 402s (out of credits), 429s
(rate limited), model calls and failures, tokens and cost, with what
`/health/alerts` is reporting at the top.

Only an admin can open it: a signed-in account whose email is in `ADMIN_EMAILS`
(comma-separated). A signed-in account's email is verified, so listing the
address is enough. A demo account is never an admin. Everyone else gets 403 from
the route and is sent back to the app by the page.

The figures come from `ops.db` in the data directory
(`kairo/storage/ops_store.py`). One row is written for each answered request,
each chat turn that broke after its reply began, and each model call. A row holds
a time, a route pattern or model name, a status, a duration and token counts: no
user, no address and no text. Rows are kept for 30 days.

Cost is tokens times the prices in `MODEL_PRICES`, US dollars per million input
and output tokens: `MODEL_PRICES={"gpt-4o-mini": [0.15, 0.6]}`. Prices change and
none are built in. A day shows no cost when a model it used has no price, since a
total that left a model out would read as the whole bill.

## Errors: Sentry

Set `SENTRY_DSN` and errors are sent to that Sentry project: unhandled errors,
and anything the server logs at ERROR, which includes a chat turn that failed
after its reply began. Sentry groups them, keeps the stack trace and can email
you about a new one.

What is sent is the error's type, message and stack trace with the lines of
source around each frame, the route pattern, the server's name and the ERROR log
line. Request bodies, cookies, headers, query strings, the address, the account's
email and network address, the values of local variables, the text to and from
the model, and the log lines before the error are not sent
(`kairo/core/observability/errors.py`; `tests/shared/test_error_tracking.py`
checks an event for each of them). An error message is sent as written, so one
that quotes its input carries that text.

## Traces: LangSmith

Set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY`, and every chat turn is
sent to the LangSmith project `LANGSMITH_PROJECT`: each model call with what the
model was shown, what it called and what it answered, and each step of the graph.
A turn is a run named `turn`, tagged with a hash of the user id, a hash of the
session, and the models used.

While Kairo is in beta, production sends the text in full: the user's messages,
the calendar, task, habit and remembered text shown to the model, the model's
tool calls, and the replies. Nothing is taken out first. A stored private note
is never shown to a model, so it is not re-sent, but the message in which the
user said the sensitive thing is in that turn's trace like any other.

This is a promise made to users, not only a setting. The privacy policy opens
with it, and the terms, the signup form, the landing page and the demo banner
repeat it (`BETA_NOTICE` in `apps/web/src/lib/site.ts`). What they say binds
whoever runs Kairo:

- Traces are read only to find and fix faults. A real user's trace is not shown
  to anyone else, in a demo, a write-up or a screenshot.
- A user who writes in to have their traces removed gets them removed. Find
  them by the `user` hash on the trace: SHA-256 of the user id, first 16
  characters.
- A trace is kept for no longer than one year. Set the LangSmith project's
  retention to a period of a year or less; if the plan's only longer setting
  runs past a year, use the shorter one or delete old traces yourself before
  they turn a year old.

To send only the structure, timing and token counts, set
`LANGSMITH_HIDE_INPUTS=true` and `LANGSMITH_HIDE_OUTPUTS=true`, and take the
beta section out of the policy in the same change. Deleting a Kairo account
does not delete its traces at LangSmith.

API keys are never traced (`tests/graph/test_graph_tracing.py`).

## Settings

| Setting | What it does | Default |
|---|---|---|
| `ADMIN_EMAILS` | Accounts that may open `/admin`, comma-separated | none |
| `MODEL_PRICES` | `{"model": [input, output]}` in US dollars per million tokens | none, so no cost is shown |
| `SENTRY_DSN` | Where errors are sent | unset, so nothing is sent |
| `SENTRY_ENVIRONMENT` | The name errors are filed under | `production` |
| `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | Trace every turn to LangSmith | off |
| `LANGSMITH_HIDE_INPUTS`, `LANGSMITH_HIDE_OUTPUTS` | Leave the text out of traces | `false` in production |
| `HEALTH_MIN_FREE_MB` | Free disk below which `/health/ready` fails | 200 |
| `OPS_ALERT_ERRORS` | Failed requests and turns in an hour that raise an alert | 3 |
| `OPS_ALERT_MODEL_FAILURES` | Failed model calls in an hour that raise an alert | 3 |
| `OPS_ALERT_P90_SECONDS` | p90 turn time in an hour that raises an alert | 30 |
