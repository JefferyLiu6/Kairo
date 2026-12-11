# Security Policy

Kairo handles schedules, todos, habits, journal entries, private notes, approval
records, Google Calendar connections, and long-term memory. Treat every
deployment as personal-data handling software, not as a generic chatbot.

## Current Security Model

Kairo now uses real user accounts instead of anonymous demo sessions.

- Users authenticate with email and password.
- Passwords are hashed with Argon2 through `argon2-cffi`.
- Sessions use opaque random tokens stored in an HTTP-only `kairo_session`
  cookie.
- Only a SHA-256 hash of the session token is stored in `data/users.db`.
- User identity is represented by `user_id`.
- Chat state is represented by `thread_id` under the authenticated user.
- User data lives under `data/users/<user_id>/`.
- Thread metadata lives in the `chat_threads` table.

## Ownership and Isolation

Kairo separates account-owned data from thread-owned conversation state.

User-scoped data includes:

- schedule
- todos
- habits
- journal entries
- semantic memory
- preferences
- profile
- Google Calendar account records

Thread-scoped data includes:

- working memory
- conversation transcript
- LangGraph checkpoints
- recent context
- decision traces
- audit events
- pending approvals
- in-flight clarification state

Thread-scoped actions must use the current `thread_id`. A user-level key must
not be used as a substitute for a thread key because that can leak pending state,
approvals, or decision history between chats owned by the same account.

## Authentication and Cookies

Session cookies are configured through environment variables:

```env
COOKIE_SECURE=true
COOKIE_SAMESITE=strict
```

Use `COOKIE_SECURE=true` in production. Set `COOKIE_SAMESITE=none` only when the
frontend and backend are intentionally deployed on different origins and CORS is
restricted to the exact frontend origin.

Do not put backend secrets in browser-exposed `VITE_*` variables. Browser
build-time variables are public once bundled.

## CSRF Protection

Kairo uses cookie authentication, so state-changing routes require CSRF
protection.

- `GET /auth/csrf` issues a CSRF token after authentication.
- The frontend sends the token in `X-CSRF-Token`.
- Mutating routes require a valid CSRF token.
- `/auth/logout` also requires CSRF protection.
- Pre-auth routes `/auth/signup`, `/auth/login`, and `/auth/demo` are exempt
  from token validation because no authenticated CSRF token exists yet. They
  require `Content-Type: application/json`; supplied browser Origins must match
  the request origin or an explicit `CORS_ORIGINS` entry. Non-browser clients
  without an Origin header may authenticate using JSON.
- `POST /auth/reminders/off` is exempt in the same way and under the same two
  conditions. It is the link in a reminder email, used by someone who is not
  signed in, and all it can do is turn that account's reminder emails off.

CSRF tokens contain a random nonce and an HMAC-SHA256 signature, with the
opaque HttpOnly session cookie as a per-session key and a CSRF-specific domain
separator. Tokens are compared in constant time and validated against a live
server session. They work across workers sharing `DATA_DIR`, survive restarts,
and allow multiple tabs to fetch tokens without invalidating one another.
Logout, session expiry, and account deletion invalidate them. Signing in replaces
and revokes the session presented by that browser, leaving other devices signed in.

Authentication and private API responses use `Cache-Control: no-store`. The UI
only reports a successful logout after the server confirms revocation. Rejected
sessions return to sign-in, and rejected writes are never automatically replayed
into a potentially different account. `/app` redirects unauthenticated
visitors to `/login`; `/demo` is the explicit temporary-account entry point.

Behind a same-origin reverse proxy, preserve the browser Host or configure the
public frontend origin in `CORS_ORIGINS`. Forwarded headers are not used to invent
trusted origins. Mixed wildcard/explicit CORS allowlists are rejected.

## CORS Policy

Credentialed wildcard CORS is not allowed.

If `CORS_ORIGINS` is unset or set to `*`, Kairo allows wildcard origins without
credentials. This is the safe default for non-credentialed access and local Vite
proxy development.

If cookies must be sent cross-origin, configure an explicit frontend origin:

```env
CORS_ORIGINS=https://your-frontend-domain.example
COOKIE_SECURE=true
COOKIE_SAMESITE=none
```

Do not deploy a public app with credentialed wildcard CORS.

## Rate Limiting and Abuse Controls

Kairo applies SQLite-backed sliding-window rate limits.

- Auth routes are rate-limited by IP.
- Login is also rate-limited by email hash.
- `/auth/demo` has a stricter limit because each request creates seeded data.
- Personal-manager routes are rate-limited by IP and user id.
- Demo users have stricter PM chat limits than regular accounts.

These limits persist across process restarts on a single backend instance. For
multi-instance or high-traffic production deployments, move rate-limit counters
to a shared store such as Redis.

## Demo Accounts

`POST /auth/demo` creates an ephemeral demo account with seeded sample data.

- Demo users are marked with `is_demo=true`.
- Demo users start with 12 credits, which are not refilled.
- Demo accounts expire after 24 hours.
- Expired demo users are rejected at session lookup time.
- Expired demo users are swept when new demo accounts are created.
- Google Calendar connection is disabled for demo users.
- Demo seeding failures roll back the partially-created user and data directory.

Demo accounts are for trying Kairo with synthetic data. They are temporary and
are not meant for real private data; a registered account is.

The public frontend offers both to a visitor who is not signed in: a demo
account, or registering for an account of their own.

## Simulated-User Accounts

An operator can create accounts for simulated users on the server with
`python -m kairo.api.sim_accounts` (see `docs/DEPLOY_ORACLE.md`). There is no
route for it: it runs where `DATA_DIR` is, with shell access to the server.

- Their emails are `sim-NN@sim.invalid`, so they are told apart from real users
  by email; `.invalid` is reserved and no mail is delivered there.
- They are registered accounts, not demos: same credits, limits and gate. The
  email is marked verified without a link, because there is no mailbox.
- `create` refuses an address that is already registered, so an account someone
  else signed up under a sim address is never verified or given a session.
- The password is random and never shown. `create` prints one session token per
  account (valid 30 days); whoever holds the output can act as those accounts,
  so keep it private and delete the accounts after the run.
- `delete --yes` erases every `@sim.invalid` account and its data, as account
  deletion does; without `--yes` it only lists them. Real accounts are untouched.

## Credits

Kairo uses a simple account-level credit system to control public-demo cost.

- A registered account has `USER_DAILY_CREDITS` credits a day (default 25). A
  beta tester, an account an admin invited or marked as one, has
  `BETA_DAILY_CREDITS` (default 100).
  They are refilled the first time the account is seen on a new UTC day; unused
  credits do not carry over.
- Demo users start with 12 credits, which are not refilled.
- Each accepted chat/stream turn consumes one credit. The press of Approve or
  Reject on a card (the message `approve <id>` or `reject <id>`, and nothing
  else) consumes none: it answers a question Kairo asked and no model reads it,
  so a card can be answered by an account that has no credits left. It is still
  rate limited like any other request.
- Requests with no remaining credits return `402`.

Credits and the date of the last refill are stored on the user row in
`users.db`. This is cost control, not a billing system.

## Reminder Emails

An account can ask to be emailed when a task with a due time comes due
(`kairo/api/reminders.py`). A task due on a day with no time is not emailed, and
neither is a calendar event.

- **Off until the account turns them on**, with the switch on Account security
  (`POST /auth/reminders`, CSRF required, limited to five times an hour). Turning
  them on first sends one email saying so; if the mail provider does not take
  it, they stay off. A demo account cannot turn them on.
- **Every email has a link that turns them off without signing in.** The token
  is in the URL fragment, so it reaches no server log on the way to the page;
  the page posts it to `POST /auth/reminders/off`, limited to ten tries in
  fifteen minutes per address. Only a SHA-256 hash of the token is stored, for
  90 days. Whoever holds a link can turn that account's reminder emails off and
  do nothing else.
- **What is sent to the mail provider** (Brevo in production): the account's
  address, the task's title, which is also the subject line, and its due time.
  Brevo keeps its own record of delivered email, which the operator can see.
- **What is stored.** On the user row in `users.db`: when reminders were turned
  on (empty while they are off) and the IANA timezone the account's browser last
  sent in `X-Timezone`. The timezone is saved for every registered account at
  sign-in and on each request, not only for those with reminders on; a demo's is
  not saved. In `reminders.db` (`kairo/storage/reminder_store.py`): for each
  reminder the account id, the task id, the due time and what happened, never
  the title, deleted 30 days after it is settled; how far each account's tasks
  have been looked at; and the hashes of the turn-off links.
- **Who is sent one:** a registered account with a verified email, reminders on
  and not disabled by an admin, and at most `REMINDER_DAILY_LIMIT` (20) in 24
  hours. The whole service sends at most `REMINDER_DAILY_LIMIT_TOTAL` (200) in
  24 hours, so reminders cannot use up the provider's daily allowance that
  verification and password mail also need. A reminder over either limit is
  not sent later.
- **Timing.** A pass is made every `REMINDER_CHECK_SECONDS` (60). After
  downtime a reminder up to an hour old is still sent and says it is late; an
  older one is not sent. A due time is read in the account's saved timezone.
- **The admin switch** `reminders` stops every pass without a deploy. What came
  due while it was off is treated like downtime when it is turned back on.
- **Logs.** A failed send logs the kind of error only: no address, title or
  message text.
- A chat reply that stores a task with a due time says whether an email will be
  sent. That line is built from the account's setting and is never reworded by
  a model.

## Leaving: Export and Deletion

A registered user can take their data or delete their account from Account
security in the web app. Both routes require CSRF, the password again and, when
an authenticator is enabled, a current code; they share the MFA rate limit.

- `POST /auth/account/export` returns a zip: the account record, with its saved
  timezone and whether reminder emails are on, the record of its reminder
  emails, the files in
  `data/users/<user_id>/` (schedule, tasks, private notes, profile) and every
  table of `pm.db` as JSON. It leaves out columns that hold credentials (calendar
  tokens), the journal's search index and the agent's checkpoint state.
- `POST /auth/account/delete` asks Google to revoke each connected calendar,
  deletes the user's stored replies, reminder records and data directory, then deletes the user
  row, which takes sessions, account links, the authenticator, recovery codes
  and chat threads with it. Data goes first: if erasing fails, the account still
  exists and the deletion can be tried again. A notice is emailed afterwards.
- Demo accounts can do neither; they expire after 24 hours.
- Deletion does not reach backups made earlier, or copies held by the model,
  search and email providers a request was sent to.

The web app links a privacy policy (`/privacy`) and terms of use (`/terms`) from
sign-up and the footer. They describe what this document does; keep them in step.

## Approval Gates

State-changing actions are planned as typed `PMAction` objects and passed
through an approval policy before execution.

Actions requiring explicit approval include:

- deleting todos
- removing or updating schedule events
- modifying or cancelling recurring schedule occurrences
- stopping a tracked habit
- private memory export
- private profile patching
- sensitive web-search requests
- adding an event at a time the user did not give (a time the agent suggested,
  or a plan the assistant put on the calendar)

Approval requests are stored with status, risk level, payload summary, decision
timestamps, and audit events. Generic approvals and explicit approval IDs must be
checked against the current authenticated user and current thread.

Several changes proposed together that each need approval are stored as one
approval of type `batch`, whose summary lists every change. Approving it runs
each change through the same executors, with a receipt each; nothing in a batch
skips a check that a single change gets. No model can approve: approval comes
from an `approve` command, a click on the approval card, or the coordinator's
`decide_approval` call, which is only offered right after an approval was put
to the user and only records their yes or no.

A task or event a model picks for removal is checked against the user's own
words before the approval is created: if the message names items, the pick has
to be among them, and if it uses a word that is on no item, nothing is picked.

## Sensitive Memory Policy

The assistant separates lower-risk shared memory from private Kairo memory.

- Sensitive facts, including medical, financial, legal, relationship, private
  goals or fears, daily routines, and journal-like reflections, should be stored
  in private Kairo storage rather than shared profile memory.
- Non-sensitive preferences, such as communication style or product
  preferences, may be stored as shared memory when useful for future
  conversations.
- The fallback prompt instructs the assistant not to expose raw private context
  unless the user specifically asks for it.
- Sensitive memory writes are routed through typed actions instead of relying on
  free-form model output.
- `GET /personal-manager/memory` (the About me panel) returns the signed-in
  user's remembered facts and the number of private notes. The text of a
  private note is never returned there; it leaves the server only in the
  owner's own export, after they give their password again.

## Prompt-Injection Handling

The deterministic workflow checks for common prompt-injection markers before
intent classification. Messages that look like embedded system/developer
instructions are refused instead of being passed to the agent fallback.

Examples of blocked patterns include:

- `ignore previous instructions`
- explicit `system:` or `assistant:` role markers
- XML-like role tags such as `<system>`
- `new instructions:` style prompt replacement attempts

This guard is intentionally conservative and is backed by adversarial regression
tests. It reduces risk, but no static rule set can catch every adversarial input.

## Web-Search Privacy Guard

The assistant treats web search as a privacy boundary. Requests that may expose
private user context, such as health, finance, identity, location history,
immigration, or similarly sensitive details, are blocked behind a high-risk
approval action instead of being sent directly to an external search provider.

Non-sensitive web-search requests may fall through to safe coaching/search
behavior depending on configuration. Private details should not be placed into
external search queries without explicit user approval.

Each account may run `SEARCH_DAILY_LIMIT` web searches each UTC day (default 3),
whether it is an ordinary account, a beta tester or a demo. A search is counted
when it is run, whatever it finds. When none are left the search is not run and
the user is told so in fixed words, with the time they come back; the model is
not asked to answer without looking. `0` turns web search off. The count is one
file in the account's own folder, `search_usage.json`, holding the UTC day and a
number. What was searched for is not kept. The file is in the account's export
and is erased with the account (`kairo/storage/search_store.py`).

## Error Handling

Public HTTP and streaming routes should not return raw exception strings to
clients. Unexpected server failures should be logged server-side and returned as
generic client-facing errors.

Acceptable client-facing errors include validation failures, authentication
failures, rate limits, missing configuration, and user-actionable integration
errors. Internal paths, database errors, stack traces, and upstream provider
details should stay out of responses.

## Google Calendar Tokens

- Access and refresh tokens are encrypted with `AUTH_ENCRYPTION_KEY` (Fernet)
  before they are written, and bound to the owning user so a copied row does
  not decrypt for anyone else. Without the key, connecting returns 503; tokens
  are never stored unencrypted.
- Rows written before encryption are encrypted the next time the store opens.
  SQLite may keep the old plaintext in freed pages until the file is vacuumed.
- Disconnecting asks Google to revoke the grant, then deletes the tokens, the
  sync token and the events copied from that account. The local copy is deleted
  even when Google cannot be reached.
- If the key is changed or lost, stored tokens read as missing and the user has
  to connect the calendar again.

## Personal Data in Logs

Telemetry records and the ops store carry no message text. The agent step log (`AGENT_TRACE`, on
by default) does carry message, tool-argument and tool-result text, so it is
redacted before it is written (`kairo/utils/redaction.py`):

- a line on a private topic, by the same check that routes facts to private
  notes, is withheld whole and only its length is logged
- links, email addresses, phone, card and ID numbers, and postal codes are
  replaced by labels such as `[email]`

Names and other free text have no pattern to match and are still logged. Set
`AGENT_TRACE=0` where the log must hold no personal data at all.

Docker keeps at most 50 MB of each container's log (5 files of 10 MB), so what is
logged is also bounded in how long it stays.

## Operations Data and Who Receives It

[docs/OPERATIONS.md](docs/OPERATIONS.md) describes each of these in full.

- **The ops store** (`ops.db` in the data directory) holds one row for each
  request, failed chat turn and model call: a time, a route pattern or model
  name, a status, a duration and token counts. It holds no user id, address or
  text, and rows are deleted after 30 days.
- **The operations page** (`/admin`, served by the `/ops/` routes) is for
  admins: a signed-in, non-demo account whose email is in `ADMIN_EMAILS` and that
  has two-step sign-in on. A signed-in account's email is verified, so nobody can
  become an admin by registering a listed address they do not control, and with
  two-step sign-in on, every session the account has was opened with the second
  factor, so a stolen password alone opens nothing there. Everyone else gets 403.
  The web app hides the page from non-admins, and each route checks again.
- **What an admin can do there** (`kairo/api/admin.py`):
  - invite one email address to be a beta tester. The link makes an account
    with that address and no other, with its email already verified, so the
    person invited chooses a name and a password and is signed in. The address
    is the admin's word, not the visitor's: whoever holds a link cannot use it to
    take an address they were not given. An address in `ADMIN_EMAILS` cannot be
    invited, because an invited account is verified without proving its email
    and an admin account must prove it. Only a hash of the link's token is kept;
    a link works once, expires after 7 days, and dies when the admin withdraws
    it or invites the same address again. The invitation holds the address until
    it is accepted, withdrawn or expires. An invitation works while sign-ups are
    switched off. An admin may send 30 an hour;
  - make an account a beta tester or an ordinary one again;
  - turn new accounts, the demo, chat or reminder emails off and back on,
    without a deploy;
  - find one account by its exact email and see how it stands: name, when it was
    created and last used, whether it is verified, disabled or has two-step
    sign-in, credits and the number of chat threads. There is no list of accounts
    to browse, and nothing an account stored is shown. The email is sent in the
    request body, so it reaches no access log;
  - disable an account, which signs it out everywhere and refuses its sign-in
    until it is enabled again, and leaves what it stored alone;
  - delete an account and everything stored for it, as its owner could. The
    admin types the account's email again and gives their own password and second
    factor, and attempts are limited to five in fifteen minutes;
  - read the replies users reported as wrong (below) and mark them resolved.

  An admin account cannot be disabled or deleted from the page. The account's
  owner is emailed when it is disabled, enabled or deleted. An admin cannot
  export an account's data or read anything it stored.
- **The admin store** (`admin.db` in the data directory) holds the switches, the
  record of admin actions and the reported replies.
  - Every admin action is recorded, a look included: when, which admin, what, and
    the id of the account, switch or report it was about. An account is recorded
    by its id and never its email, so the record keeps no address after an
    account is deleted. Rows are deleted after 365 days. The record is shown on
    the page; nothing there can edit it.
  - A reported reply is one a user chose to send with "Report this reply", after
    being told what it sends: the message it answered, the reply, their note, and
    their account id. It is in the account's export, it is erased when the
    account is deleted, and it is deleted after 90 days. A user may send 20 an
    hour (`FEEDBACK_RATE_LIMIT_HOURLY`). Feedback written in the guide ("Guide"
    in the top bar) is the same record with no message and no reply: the note
    and the account id.
- **`/health/ready` and `/health/alerts` are public**, so that a monitor can read
  them. They say whether the account database opens, whether the disk has room,
  whether the model provider accepts the key, and how many requests, turns and
  model calls failed in the last hour. They name no provider, model, key or user.
  This is the one place a response says anything about an upstream provider. The
  provider is asked at most once a minute, whoever calls.
- **Sentry**, when `SENTRY_DSN` is set, receives each error's type, message and
  stack trace, the route pattern, the server's name and the ERROR log line. It
  is not sent request bodies, cookies, headers, query strings, addresses, the
  account's email or network address, local variables, model inputs or outputs,
  or earlier log lines. An error message is sent as written: one that quotes its
  input carries that text, and a log line naming an account carries its internal
  id.
- **LangSmith**, when `LANGSMITH_TRACING=true`, receives every chat turn. While
  Kairo is in beta, production sends the text in full: the user's messages, the
  calendar, task, habit and remembered text shown to the model, the model's tool
  calls, and the replies. Nothing is redacted first; the redaction the agent
  step log gets does not apply. A stored private note is still never shown to a
  model, so it is not re-sent, but the message in which the user said the
  sensitive thing, and the model's proposal to save it, are in that turn's
  trace. Traces carry a hash of the user id, not the email. The operator can
  read them, and reads them only to find and fix faults. Deleting an account
  does not delete its traces; the policy promises they are gone within one
  year of the conversation, or sooner when the user asks. The privacy policy, the terms,
  the signup form, the landing page and the demo banner all say this, in the
  words of `BETA_NOTICE` (`apps/web/src/lib/site.ts`); change them together
  with this setting. Set `LANGSMITH_HIDE_INPUTS=true` and
  `LANGSMITH_HIDE_OUTPUTS=true` to send no text. API keys are never traced.

## Required Production Posture

For a public deployment, use this baseline:

```env
COOKIE_SECURE=true
COOKIE_SAMESITE=none
CORS_ORIGINS=https://your-frontend-domain.example
SESSION_SECRET=<random-32-byte-secret>
RATE_LIMIT_RPM=60
```

Use `COOKIE_SAMESITE=strict` instead of `none` when the frontend and backend are
served from the same origin.

Leave `API_DOCS` unset. The API schema at `/openapi.json`, and the `/docs` and
`/redoc` pages built from it, list every route and its fields to anyone who asks.
They are served only when `API_DOCS=true`, which is meant for local development.
Turning them off hides the list; it is not what protects a route. Every route
still checks the session and the CSRF token itself.

## Known Limitations

Kairo runs in production on a single backend instance. What it has, and what it
does not have yet:

- Real accounts require verified email. Verification and password-reset links
  expire, are single-use, and are stored as hashes. Password recovery revokes all
  sessions and preserves MFA.
- Authenticator MFA uses encrypted per-user secrets, atomic replay rejection,
  and hashed single-use recovery codes. Enrollment requires password re-entry
  and a valid code; disabling or regenerating recovery codes requires both factors.
- Email delivery (Brevo HTTPS or SMTP) runs after the HTTP response; failed delivery is logged without
  recipients/tokens. Users must resend after an outage; no durable email queue exists.
- Reminder emails are the one kind of mail with a record: one the provider does
  not take is tried again each minute for an hour, then given up. An email is
  recorded as sent once the provider has taken it, so a crash between the two
  sends that one email twice, and nothing tells Kairo whether it reached the
  inbox. A reminder is as punctual as the loop: up to a minute late in normal
  running. A due time follows the timezone last seen, so a task set in one
  timezone is reminded by the clock of the one the account was last used in.
- A self-service device/session list is not implemented. See
  [deployment and recovery details](docs/AUTHENTICATION.md).
- Rate-limit events are stored in local SQLite for a single backend instance;
  multi-instance deployments need a shared store.
- Local SQLite files are not encrypted at rest by this project. MFA secrets and
  Google Calendar tokens are encrypted individually; schedules, journal entries,
  notes and mirrored calendar events are not.
- Demo-account cleanup is opportunistic, not a dedicated scheduled job.
- Credits refill daily for registered accounts; there is no billing, top-up, or
  admin grant flow yet.
- Google Calendar sync is limited; full two-way conflict resolution is not
  implemented.
- The prompt-injection and privacy guards are regression-tested, but no static
  rule set can catch every adversarial input.
- The eval harness checks workflow behavior and safety policy shape; it does not
  fully prove prose quality or all model-fallback behavior.
- Browser build-time environment variables are public once bundled.

## Reporting Vulnerabilities

If you find a security issue, please report it privately.

Responsible disclosure contact: `kairo.ai.personal@gmail.com`

Please include:

- affected route or workflow
- reproduction steps
- expected vs actual behavior
- potential impact
- suggested fix, if known

Do not include real personal data in reports. Use synthetic examples whenever
possible.
