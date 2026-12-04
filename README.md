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

🚧 Work in progress — **M0 (skeleton)**. See [`docs/PLAN.md`](docs/PLAN.md) for the milestone plan
and [`CLAUDE.md`](CLAUDE.md) for the design decisions. Measured numbers will be added here only once
they are actually measured.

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
planned).

## Quick start

```bash
uv sync           # install
make test         # lint + types + tests (model mocked)
make seed         # build the synthetic DB
make up           # start the n8n + Mailpit showcase stack
```

## Where this would connect (not built)

Salesforce, Concur, voice intake, and real venue/ticketing integrations are out of scope; the README
notes where they would plug in. Email uses a local Mailpit catcher — no real mail is ever sent.

## License

MIT — see [`LICENSE`](LICENSE).
