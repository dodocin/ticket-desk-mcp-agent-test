# CLAUDE.md — Ticket Desk Agent

Guidance for Claude Code working in this repo. Read this first every session.

## What this is

A public, open-source demo of **internal ticket triage for corporate client entertainment**.
An employee asks in plain language ("Need 4 Lakers tickets for Acme next Friday, closing their
renewal"); the system turns that into a structured, validated request, runs compliance rules in
code, auto-approves low-risk requests and escalates the rest to a manager, allocates seats through
approval-gated tools, notifies the requester, and logs every run with cost, latency, and whether a
human had to fix anything.

It is a **portfolio piece** aimed at AI-engineering / forward-deployed / AI-automation roles. The
point it must prove: *AI systems people can trust — measured before and after, with guardrails,
handed over so non-technical teams actually use them.*

## Hard rules (never break)

- **The company is fictional.** Name: **Suiteside Hospitality** — an invented, non-realistic
  placeholder (the earlier "Courtside Hospitality" was dropped because it collides with real
  businesses). All data is synthetic. Never use a real company's name, logo, or branding, and never
  describe this as any real company's system.
- **No secrets in code or commits.** Use `.env` (gitignored); commit `.env.example`. Never print or
  commit API keys.
- **Rules in code, judgment in the model.** The LLM only extracts fields and flags ambiguity.
  Compliance and risk decisions are deterministic Python. The model can't be talked out of a rule.
- **Read-only by default.** Write tools require a valid approval token. The MCP server never exposes
  raw SQL.
- **Only measured numbers in the README.** Mark anything not done as not done.
- **Default to the cheap model in development.** Run the full real-model eval only when Doruk asks.

## Who writes what

Doruk writes the **core logic himself**: the rules engine, the intake resolution logic, and the
approval-token check. For those, Claude Code **proposes the interface and types, writes the tests
first, explains the approach, and reviews Doruk's implementation** — and does **not** write the
implementation unless asked.

Claude Code may write: scaffolding, tooling, seed-data generators, MCP/FastAPI adapters, tests, the
eval runner, docker-compose, CI, docs, and the fallback approval page.

## How we work

- **Confirm before every commit.** Show the diff and a one-line summary; Doruk approves each commit.
  Small commits, conventional messages.
- **Ask before** adding a dependency, changing an architecture decision (see below), or changing the
  schema.
- **Keep CI green.** Every new behavior gets a test.
- **Keep `docs/PROGRESS.md` current**: what changed, what was measured, what's next.
- **Be honest in docs.** Measured numbers only.

## Architecture (do not change without agreement)

**One domain layer, two front doors.** All business logic lives in a pure-Python `domain/` package.
The FastAPI service and the MCP server are thin adapters over it — no logic duplicated between what
n8n calls and what Claude calls. The n8n path and the MCP path must converge on the *same* domain
functions (e.g. FastAPI `/allocate` and MCP `reserve_tickets` both call the one allocation op).

```
 email/form ─▶ n8n (showcase) ─▶ FastAPI service ─┐
                                                  ├─▶ domain/ (pure Python) ─▶ SQLite
 Claude Desktop / Code ─▶ MCP server (stdio) ─────┘
```

Decided with Doruk (deviations from the original kickoff):
- **n8n is a showcase over a Python orchestrator**, not the source of truth. The orchestrator lives
  in Python (testable); n8n calls the same FastAPI endpoints to demonstrate the no-code skill.
- **Tests mock the model.** Real-model evals run locally via `make eval`. CI runs no live LLM calls
  (at most a tiny recorded-cassette smoke test).
- **MCP stdio only** for the demo. Streamable-HTTP transport is deferred to post-M4.
- **Approval token: opaque, DB-backed, single-use**, bound to `request_id` + action, short TTL.
  Auto-approve mints the same kind of token programmatically. Verification is plain Python in the
  domain layer (`verify_approval_token`).
- **SQLite via SQLAlchemy 2**, with a seed script and a `reset` command (state must be reproducible
  and resettable; this sandbox is reused later by an eval project, "Dojo"). Fixed random seed.
- **Narrow tools, excellent descriptions and typed schemas.** Each tool does one thing.

## Repo layout

```
src/ticketdesk/{domain,api,mcp_server,intake,rules,db,metrics}/
seed/  evals/  n8n/  docs/  tests/
docker-compose.yml  Makefile  pyproject.toml  README.md  CLAUDE.md
```

## Tech stack

Python 3.12, uv, ruff, mypy (strict), pytest, FastAPI, Pydantic v2, SQLAlchemy 2, SQLite, official
MCP Python SDK, Anthropic Python SDK, n8n (docker), Mailpit (docker), docker-compose, GitHub Actions
(lint, types, tests; no live evals). MIT license. Model names come from config, never hard-coded in
logic.

## Commands

```
make seed     # build and populate the synthetic SQLite DB (fixed seed)
make reset    # reset DB to the seeded state
make test     # ruff + mypy + pytest (model mocked)
make eval     # run the real-model eval set (costs money; only when asked)
make mcp      # run the MCP server over stdio
make up       # docker-compose up (n8n, Mailpit, service)
```

## Key behaviors

- **Intake** (`POST /intake`): raw text → `TicketRequest` (Pydantic) via structured output →
  code-based resolution against the DB (fuzzy event/account match, fill IDs, record ambiguities) →
  validation; on failure re-ask the model with the error (max 2 retries); cheap model by default,
  stronger model on the second validation failure. Every call logged to `runs`.
- **Rules** (`POST /rules`): deterministic. Returns `auto_approve | needs_approval | reject` +
  `reasons[]`. Gates on **structured resolution state, never the model's free-text ambiguities**
  (the model over-flags — measured 100% false-flag rate, see `evals/NOTES.md`).
  - **auto_approve** iff all of: event + account + quantity resolved; tier known; per-seat face ≤
    $500 (per-guest limit); request total (qty × tier face) ≤ requester's approval limit; account
    YTD gift + total ≤ $20k (annual cap); account not government; event > 48h away.
  - **reject** iff the gift would push the account over the $20k annual cap (the one non-waivable
    stop). Everything else non-auto is **needs_approval** — incl. government, over per-guest /
    requester limit, same-day / <48h, missing or ambiguous info (unknown account/event → triage,
    not reject), tier unknown.
- **Approval + write**: needs-approval → manager via Slack (n8n send-and-wait) or the fallback
  approval page → approval mints a single-use token → orchestrator calls the write tool → domain
  verifies the token → write + `audit_log`.
- **Logging**: `runs` captures model/prompt-version/tokens/cost/latency/outcome/human_fixed per step;
  `audit_log` is append-only for every state mutation with the acting identity.

## Evals

`evals/requests.jsonl` (intake + rules decision), `evals/mcp_questions.jsonl` (staff questions
through MCP tools), `evals/scenarios.yaml` (end-to-end, assert final DB state). The scoring rubric is
fixed before labels are written (exact match for IDs/quantities, normalized for names, defined
ambiguity-recall and "zero unauthorized writes" checks). Doruk writes/reviews every expected label.
`make eval` → table + JSON in `evals/results/`.
