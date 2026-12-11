# Deploy the backend on Oracle Cloud (free, with durable storage)

Render's free web service wipes its disk whenever it sleeps, restarts or
redeploys, so signed-in users lose their accounts and data. An Oracle Cloud
Always Free VM keeps its disk, never sleeps and costs nothing. The frontend stays
on Vercel; only the backend moves.

What runs on the VM (all from this repo):

- `backend`: the same FastAPI image as before (`Dockerfile.agent-python`), with
  user data in the Docker volumes `kairo_pm_data` and `kairo_pm_vault`.
- `caddy`: HTTPS in front of the backend. It gets a free certificate for
  `<your-ip-with-dashes>.sslip.io`, a hostname that points at your VM's IP, so
  you don't need to buy a domain.

Files: [`deploy/oracle/`](../deploy/oracle/) (`compose.yml`, `Caddyfile`,
`setup.sh`, `deploy.sh`, and `dc.sh`, which runs `docker compose` with the
right files).

## 1. Create the VM

1. Sign up at <https://www.oracle.com/cloud/free/>. Pick your home region
   carefully; Always Free resources only live there. Oracle asks for a card to
   verify you; Always Free resources are not charged.
2. **Compute → Instances → Create instance**.
   - **Image**: the default Oracle Linux 9 or Canonical Ubuntu 24.04; `setup.sh`
     handles both. You log in as `opc` on Oracle Linux and as `ubuntu` on Ubuntu.
   - **Shape**: Ampere `VM.Standard.A1.Flex`, 2 OCPUs and 12 GB memory (the free
     allowance is 4 OCPUs and 24 GB in total).
   - **Networking**: keep the default new VCN and public subnet, with
     **Assign a public IPv4 address** on.
   - **SSH keys**: upload your public key (for example `~/.ssh/id_ed25519.pub`),
     or let Oracle generate a pair and download the private key.
   - If you get **Out of capacity**, try another availability domain, or try
     again later; free Ampere capacity comes and goes.
3. Note the instance's **public IP**. It stays the same unless you delete the VM.

## 2. Open ports 80 and 443

**Networking → Virtual cloud networks →** your VCN **→ Security Lists → Default
Security List → Add Ingress Rules**:

| Source CIDR | IP protocol | Destination port |
| ----------- | ----------- | ---------------- |
| `0.0.0.0/0` | TCP | `80,443` |

(The VM also has its own firewall, firewalld on Oracle Linux and iptables on
Ubuntu; `setup.sh` opens the same ports there.)

## 3. Install and configure

If Oracle generated the SSH key, keep it private first:
`chmod 600 <the downloaded .key file>`, and add `-i <that file>` to every `ssh`
below. Use `opc@` on Oracle Linux and `ubuntu@` on Ubuntu.

From your own machine, in a clone of this repo:

```bash
ssh opc@<PUBLIC_IP> 'bash -s <PUBLIC_IP>' < deploy/oracle/setup.sh
```

`setup.sh` installs Docker and git, opens the firewall, clones the repo to
`~/kairo`, and creates
`~/kairo/.env.production` with `API_DOMAIN` and `PUBLIC_URL` already set to
`https://<ip-with-dashes>.sslip.io`.

Fill in the rest of `~/kairo/.env.production` (`nano ~/kairo/.env.production`)
by copying each value from the Render backend's **Environment** page
(`ssh opc@<PUBLIC_IP>` first). In
particular:

| Variable | Value |
| -------- | ----- |
| `AUTH_ENCRYPTION_KEY`, `SESSION_SECRET` | Copy Render's values exactly |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`, `MODEL`, `PM_MODEL` | Copy from Render |
| `AUTH_EMAIL_PROVIDER`, `AUTH_EMAIL_FROM`, `BREVO_API_KEY` | Copy from Render |
| `CORS_ORIGINS`, `AUTH_PUBLIC_URL` | `https://kairo-mu-two.vercel.app` |
| `COOKIE_SECURE` / `COOKIE_SAMESITE` / `TRUST_PROXY_HEADERS` | `true` / `lax` / `true` |
| `PUBLIC_URL`, `API_DOMAIN` | Leave as `setup.sh` wrote them |
| `GOOGLE_CALENDAR_REDIRECT_URI` | Only if you use Google Calendar: leave it empty (it becomes `PUBLIC_URL` + `/personal-manager/google-calendar/callback`) and add that URL to the OAuth client in Google Cloud Console |

## 4. Start it

```bash
ssh opc@<PUBLIC_IP>
cd ~/kairo && bash deploy/oracle/deploy.sh
```

The first build takes a few minutes. Then open
`https://<ip-with-dashes>.sslip.io/health`; it should show `{"status":"ok"}`.
`/health/ready` goes further and says whether chat can work: it should show
`"status":"ok"` with the storage, disk and model checks all `ok`.

## 5. Point Vercel at it

In [`apps/web/vercel.json`](../apps/web/vercel.json), change the `/api` rewrite's
destination from the Render URL to the new one:

```json
"destination": "https://<ip-with-dashes>.sslip.io/:path*"
```

Commit and push; Vercel redeploys on its own. Then check durability: sign up,
add an event, run `bash ~/kairo/deploy/oracle/dc.sh restart backend` on the
VM (or `deploy.sh` again), and sign back in. Your account and event should still be
there.

Once that works, suspend the Render service (Render dashboard → the service →
**Settings → Suspend**).

## Day to day

- **Deploy new code**: `cd ~/kairo && bash deploy/oracle/deploy.sh`. Data is kept.
- **Logs**: `bash ~/kairo/deploy/oracle/dc.sh logs -f backend`. Each service
  keeps at most 50 MB of them.
- **Is it working, and how is it doing**: [OPERATIONS.md](OPERATIONS.md) covers
  the health routes, the hourly alert email, the admin's operations page, Sentry
  and LangSmith. To use them, add `ADMIN_EMAILS`, `MODEL_PRICES`, `SENTRY_DSN`
  and the `LANGSMITH_*` settings to `~/kairo/.env.production` and run
  `deploy.sh`.
- **Back up**: in the Oracle console, open the instance's **Boot volume** and
  create a backup (Always Free includes 5 volume backups). For a file copy of
  just the data:

  ```bash
  cd ~/kairo && bash deploy/oracle/dc.sh stop backend
  docker run --rm -v kairo_pm_data:/data -v "$PWD":/out alpine \
    tar czf /out/kairo-data-$(date +%F).tgz -C /data .
  bash deploy/oracle/dc.sh start backend
  ```

- **Accounts for simulated users**: created and removed on the VM, never
  through a route. `create` prints session tokens; keep the file private.

  ```bash
  cd ~/kairo && (umask 077 && bash deploy/oracle/dc.sh exec -T backend \
    python -m kairo.api.sim_accounts create --count 20 > ~/sim-accounts.json)
  bash deploy/oracle/dc.sh exec -T backend python -m kairo.api.sim_accounts list
  bash deploy/oracle/dc.sh exec -T backend python -m kairo.api.sim_accounts delete --yes
  ```

  They are ordinary accounts with `sim-NN@sim.invalid` emails and the usual
  daily credits; see "Simulated-User Accounts" in `SECURITY.md`, and
  `docs/SIMULATED_USERS.md` for running simulated users with them.

- **Never** run `dc.sh down -v` or `docker volume rm` on the VM; that
  deletes every user's data.

## Things to know

- **Idle reclaim**: Oracle may reclaim an Always Free VM that stays almost
  completely idle for 7 days (very low CPU, network and memory use). Upgrading
  the account to Pay As You Go keeps Always Free resources free and stops
  reclaiming; set a budget alert at $1 if you do.
- **One server**: the backend runs as a single instance with SQLite, which is
  the design; nothing listens for a few seconds while `deploy.sh` or
  `dc.sh restart backend` restarts it. Two things cover that gap:
  - Caddy keeps trying to connect for up to 30 seconds (`lb_try_duration` in
    the `Caddyfile`) instead of answering 502 at once. That saves a request
    with no body, such as a page loading its data. A request with a body is
    answered 502 once the backend is back, because Caddy can send a body only
    once.
  - The web app sends a chat message again by itself when it gets a 502, 503
    or 504 that Kairo did not write, waiting a little longer each time, for
    about 25 seconds (`restartRetry` in `apps/web/src/api.ts`). Each message
    carries one idempotency key, so it is carried out once.

  So a message sent during a restart is answered a few seconds late. Any
  other write in that gap (a setting, a report) gets "Kairo can't be reached
  right now" and is tried again by the person.

  This depends on the backend letting go of its port the moment it is asked
  to stop, which uvicorn does; `apps/api/main.py` must install no signal
  handler of its own (`tests/api/test_shutdown.py`). A reply already in
  flight gets 8 seconds to finish (`--timeout-graceful-shutdown` in
  `Dockerfile.agent-python`); past that the turn is cancelled, recorded as
  interrupted, and the person is told to check what was saved.

  **Never add `request_buffers` to the `Caddyfile`** to make Caddy resend
  bodies. With Caddy 2.10 a buffered body that is retried is returned to its
  pool twice, and afterwards requests are sent on with an empty body or with
  another request's body. It was live for six minutes on 2026-12-11 and
  taken out; no signed-in request passed through it.
- **Changing the `Caddyfile`**: it is mounted into the Caddy container as one
  file, and a running container keeps the copy it started with. `deploy.sh`
  compares the two and restarts Caddy when they differ, which drops
  connections for a second or two.
- **The IP is the address**: if you delete and recreate the VM, its IP and so
  its `sslip.io` hostname change; update `API_DOMAIN`, `PUBLIC_URL` and
  `vercel.json` to match.

## Reference: Docker Compose, environment variables, and data

The repo includes a Docker Compose setup for a single-VM deployment:

```bash
cp .env.production.example .env.production
# Fill in .env.production, then:
docker compose --env-file .env.production up --build
```

Compose starts:

- `backend` on `${AGENT_PORT:-8766}` with FastAPI, the agent graph, SQLite state,
  audit logs, approvals, and optional Google Calendar sync.
- `frontend` on port `80`, served by nginx from the Vite production build.

Required production/demo env vars:

| Variable | Purpose |
| -------- | ------- |
| `PUBLIC_URL` | Public backend origin, used for Google OAuth redirect derivation |
| `SESSION_SECRET` | Secret used to sign Google OAuth state |
| `COOKIE_SECURE` | Set to `true` for production HTTPS cookies |
| `COOKIE_SAMESITE` | Use `lax` when Vercel proxies `/api` to the backend; use `none` only for direct cross-origin API calls |
| `CORS_ORIGINS` | Explicit comma-separated frontend origins allowed to call the backend with cookies |
| `VITE_API_BASE` | Browser-facing API base. Use `/api` with the Vercel rewrite. |
| `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` | Live model provider for web chat |

Optional deploy flags:

| Variable | Default | Purpose |
| -------- | ------- | ------- |
| `MODEL` | provider default (`gpt-6-luna` for OpenAI) | The model web chat runs on |
| `REASONING_EFFORT` | `none` for `gpt-6-luna`, else not sent | Sent as `reasoning_effort` to OpenAI models; empty sends nothing. `gpt-6-luna` refuses tool calls on Chat Completions with reasoning on, and models without reasoning reject the field |
| `PM_MODEL` | `MODEL` fallback | The small model. It rewords each reply so it sounds like an assistant |
| `KAIRO_VOICE` | unset | Set to `off` to send replies as the records give them, without the rewording call |
| `USER_DAILY_CREDITS` | `25` | Chat turns a registered account gets each UTC day |
| `BETA_DAILY_CREDITS` | `100` | Chat turns a beta tester gets each UTC day: an account an admin invited or marked as one |
| `RATE_LIMIT_RPM` | `60` | Per-IP and per-user PM requests per minute; `0` disables this limiter |
| `PM_DEMO_RATE_LIMIT_RPM` / `PM_DEMO_RATE_LIMIT_DAILY` | `20` / `100` | Stricter PM chat limits for temporary demo users |
| `AUTH_DEMO_RATE_LIMIT_RPM` / `AUTH_DEMO_RATE_LIMIT_DAILY` | `2` / `25` | Public demo-account creation limits by IP |
| `FEEDBACK_RATE_LIMIT_HOURLY` | `20` | Replies one user may report as wrong in an hour |
| `SEARCH_DAILY_LIMIT` | `3` | Web searches one account may run each UTC day, whichever kind of account it is; `0` turns web search off |
| `AUTH_LOGIN_EMAIL_LIMIT_15M` | `5` | Login attempts per email hash per 15 minutes |
| `API_DOCS` | `false` | Serve the API schema at `/openapi.json`, with `/docs` and `/redoc`. Leave it off on a public deployment |
| `TRUST_PROXY_HEADERS` | `false` | Trust `CF-Connecting-IP` / `X-Forwarded-For` only behind a trusted proxy |
| `GOOGLE_CALENDAR_CLIENT_ID` / `GOOGLE_CALENDAR_CLIENT_SECRET` | unset | Enables Google Calendar OAuth |
| `GOOGLE_CALENDAR_REDIRECT_URI` | derived from `PUBLIC_URL` | Override OAuth callback URL |

Data storage:

- Docker uses named volumes: `pm_data` mounted at `/data` and `pm_vault` at `/vault`.
- `/data/users.db` stores account, auth-session, and chat-thread metadata.
- `/data/users/<user_id>/` contains each user's PM SQLite files, profile, decision
  traces, audit events, approvals, conversation logs, calendar mirrors, and
  fallback logs.
- A registered account gets `USER_DAILY_CREDITS` credits each UTC day (default
  25), and a beta tester `BETA_DAILY_CREDITS` (default 100). A demo account gets
  12, once. Each accepted chat turn consumes one credit; pressing Approve or
  Reject on a card consumes none.
- The Vercel deployment proxies `/api/*` to the backend through
  `apps/web/vercel.json`. This keeps auth cookies first-party on mobile browsers.
- These stores are intentionally gitignored and should be backed up or destroyed
  according to the sensitivity of the demo data.

Do not expose publicly:

- Do not commit `.env`, `.env.production`, provider keys, Google OAuth secrets, or
  populated `data/`, `apps/api/data/`, `vault/`, `apps/api/vault/`, or workspace volumes.
- Do not put backend secrets in `VITE_*` variables. Vite variables are embedded
  into browser JavaScript.
- Do not deploy credentialed wildcard CORS. Prefer same-origin `/api` proxying;
  direct cross-origin cookies require an explicit `CORS_ORIGINS` value.
