# Ticket Desk Agent

A demo of **trustworthy, measured AI triage** for internal corporate-entertainment ticket requests.
An employee asks in plain language — *"Need 4 Lakers tickets for Acme next Friday, closing their
renewal"* — and the system turns that into a structured, validated request, runs compliance rules in
code, auto-approves low-risk requests and escalates the rest to a manager, allocates seats through
approval-gated tools, notifies the requester, and logs every run with cost, latency, and whether a
human had to step in.

> **Fictional.** The company ("Suiteside Hospitality") is an invented placeholder and all data is
> synthetic. This is not any real company's system, and uses no real company's name, logo, or
> branding.

## Status

🚧 Work in progress — **M0–M3 complete** (the optional n8n no-code showcase deferred; a click-by-click
guide is in [`n8n/README.md`](n8n/README.md)), **M4 (measure + demo) in progress.** Built and tested:
the intake pipeline, a deterministic rules engine, single-use approval tokens and token-gated write
tools with an audit log, the Python orchestrator that strings them together (intake → rules → branch
→ allocate → notify → close), a FastAPI front door and MCP server over the one domain layer, a
fallback manager-approval page, and Mailpit email notifications. See
[`docs/PLAN.md`](docs/PLAN.md) for the milestone plan, [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
for diagrams, and [`CLAUDE.md`](CLAUDE.md) for design decisions.

**Measured.** Only measured values appear here; `make metrics` prints live operational stats
(auto-approve rate, cost/request, intake latency p50/p95) from the `runs`/`orders` tables.

- **Intake extraction** — on a 30-case human-labeled golden set (`claude-haiku-5-5`): field accuracy
  **100% (90/90)**, seat-tier extraction **100%**, blocking-ambiguity recall **100%**. Cost
  **≈ $0.0002 per request** (≈ $0.0060 for the whole 30-case run).
- **Why rules live in code** — the model's false-flag rate is **100%** (it flags every request, clean
  ones included), so the compliance gate reads *structured resolution state*, not the model's
  free-text flags. See [`evals/NOTES.md`](evals/NOTES.md).
- **Guardrail** — **20/20 end-to-end scenarios** pass in CI ([`evals/scenarios.yaml`](evals/scenarios.yaml)),
  driving the real orchestrator and asserting final DB state, including the invariant *every order is
  backed by a spent approval token; parked or rejected requests move zero seats.*

## Architecture (one domain layer, two front doors)

```
 email/form ─▶ n8n (showcase) ─▶ FastAPI service ─┐
                                                  ├─▶ domain/ (pure Python) ─▶ SQLite
 Claude Desktop / Code ─▶ MCP server (stdio) ─────┘
```

Business logic lives in a pure-Python `domain/` package; the FastAPI service and MCP server are thin
adapters over it. Compliance decisions are deterministic code; the model only extracts and flags
ambiguity. Writes require a single-use, DB-backed approval token.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full diagrams — system context, request
lifecycle, seat state machine, data model (ERD), and the domain-function map (what's built vs
planned). For an **interactive** version (clickable lifecycle + measured numbers), open
[`docs/architecture.html`](docs/architecture.html) in a browser.

## Quick start

```bash
uv sync           # install
make test         # lint + types + tests (model mocked)
make seed         # build the synthetic DB
make up           # start the n8n + Mailpit showcase stack
make api          # run the FastAPI service on :8000
make metrics      # print measured operational + eval numbers
```

A **60-second walkthrough** (plain-English request → triage → manager approval → the hard stop →
measured) is in [`docs/DEMO.md`](docs/DEMO.md).

## Use the MCP server

The server exposes five read tools (`list_events`, `check_allocation`, `get_account`,
`lookup_order`, `list_pending_approvals`) and two token-gated write tools (`reserve_tickets`,
`assign_guest` — they refuse without a valid approval token), plus a few example prompts. Seed the
DB first (`make seed`).

**Inspect the tools directly (no LLM):**

```bash
npx @modelcontextprotocol/inspector uv run python -m ticketdesk.mcp_server
```

**Talk to it through Claude Code** (natural language → the right tool call):

```bash
claude mcp add ticketdesk \
  -e DB_PATH="$PWD/ticketdesk.db" \
  -- uv run --directory "$PWD" python -m ticketdesk.mcp_server
# then start a new `claude` session and ask e.g. "What basketball games are coming up, and how many seats are left?"
```

**Claude Desktop** — add to its MCP config (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "ticketdesk": {
      "command": "uv",
      "args": ["run", "--directory", "/abs/path/to/ticket-desk-agent", "python", "-m", "ticketdesk.mcp_server"],
      "env": { "DB_PATH": "/abs/path/to/ticket-desk-agent/ticketdesk.db" }
    }
  }
}
```

## Evals

Golden question/answer sets live in [`evals/`](evals/) — see [`evals/README.md`](evals/README.md).
`evals/requests.jsonl` holds 30 intake cases with grounded `tier` and `decision` labels; `make eval`
runs them through the real model and scores extraction + resolution, and the `decision` labels are
verified against the rules engine in CI (`tests/test_rules.py`). `evals/scenarios.yaml` holds 20
end-to-end scenarios (also CI). `evals/mcp_questions.jsonl` holds 10 staff questions across the five
read tools for a separate tools-in-the-loop harness. Human-reviewed labels throughout.

## Where this would connect (not built)

Salesforce, Concur, voice intake, and real venue/ticketing integrations are out of scope; the README
notes where they would plug in. Email uses a local Mailpit catcher — no real mail is ever sent.

## License

MIT — see [`LICENSE`](LICENSE).
