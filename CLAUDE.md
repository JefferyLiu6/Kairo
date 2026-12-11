# Kairo

A personal-manager assistant: a FastAPI backend in `apps/api` and a React web app
in `apps/web`. [ARCHITECTURE.md](ARCHITECTURE.md) has the full design. This file
is what to know before changing code.

## Commands

| Command | What it does |
|---|---|
| `make install` | Install backend (uv) and web (pnpm) dependencies |
| `make dev` | Backend on :8766, web on :5173 |
| `make lint` | ruff and a compile check on the backend, `tsc` on the web app |
| `make test` | Backend tests, web tests, the 252-case offline suite, a smoke check |
| `make verify` | Lint, test and web build; what CI runs |

One backend test: `cd apps/api && uv run pytest tests/graph/test_graph_turns.py -k <name>`.

## Where new code goes

- **Web chat runs on the agent graph**, `apps/api/kairo/agents/graph/`. Its tests
  are in `apps/api/tests/graph/`.
- **A capability is a domain** in `apps/api/kairo/domains/`: typed argument
  models and tools, registered in `catalog.py`. Adding one is a module plus one
  line there; the graph's nodes should not need editing.
- **A tool never writes.** It proposes typed commands (`PMAction`) that the gate
  checks and the executors in `kairo/tools/executors/` carry out. A change that
  needs the user's approval goes through the approval flow.
- **Stores** are in `kairo/storage/`. Per-user data lives under
  `data/users/<user_id>/`; get the directory from `pm_dir`.
- **"Orchestrator" now means web chat.** The component of that name was removed,
  but the name is in the route (`/orchestrator/stream`), in stored data (the
  `orchestrator_turns` table, the `orchestrator` label in the decision log) and
  in the code that reads and writes them (`OrchestratorConfig`,
  `log_orchestrator_turn`). Do not add new names with it.

## Do not extend

Fix bugs in these; add no features and do not copy their patterns into new
code.

- The typed workflow in `kairo/agents/personal_manager/`. It came before the
  graph, serves `/personal-manager/chat` and `/personal-manager/stream`, and is
  what the offline suite runs. The graph imports nothing from it, and a test
  keeps it that way: what both need lives in `kairo/agents/approvals/`,
  `kairo/agents/config.py` and `kairo/agents/conversation_memory.py`.
- The schedule functions in `kairo/storage/store.py` that take a JSON string and
  return an `"OK: …"` or `"Error: …"` string (`schedule_add`, `schedule_update`
  and the rest). They began as model tools. An executor reads the typed command
  and converts with `_plain` only to call them; a new store function takes and
  returns typed values.

## Conventions

- When a pattern is replaced, remove the old one in the same change, or add it
  to the list above. Anything left in the repo gets copied.
- Do not import a `_private` name from another module in new code; give it a
  public name where it is defined.
- Do not silence a check: no `# type: ignore`, `any`, `# noqa`, skipped or
  expected-to-fail tests, or `except Exception: pass` to get a change through.
- A change to behaviour or settings updates `SECURITY.md`, `docs/` and the
  three `.env` example files in the same change.
- A person is never shown a status number, an exception's text or the server's
  raw reply. In the web app a failed request is a `RequestFailed` from
  `apps/web/src/api.ts`, and a page turns a caught error into words only with
  `whatToSay`. A `detail` the backend sends is a sentence written for the person.
- The offline suite (`make test-evals`) covers the previous path. The graph is
  scored by `make eval-blind path=graph`, which calls the configured model.
- A commit message is one plain sentence saying what changed.
