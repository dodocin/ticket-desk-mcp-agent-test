# PLAN.md — Ticket Desk Agent

Milestones M0–M4 with checklists. Order reflects decisions made with Doruk: pull the two riskiest
seams earlier — a **thin vertical MCP slice** and the **approval-token flow** — and demote n8n from
orchestrator to showcase over a Python orchestrator.

Legend: `[ ]` todo · `[~]` in progress · `[x]` done. "D" = Doruk writes (Claude writes tests first
and reviews). "C" = Claude writes.

---

## M0 — Repo + CLAUDE.md

Goal: a clonable skeleton with tooling and green CI.

- [ ] (C) Repo skeleton: `src/ticketdesk/{domain,api,mcp_server,intake,rules,db,metrics}/`,
      `seed/ evals/ n8n/ docs/ tests/`.
- [ ] (C) `pyproject.toml` (uv), ruff, mypy strict, pytest configured.
- [ ] (C) `.env.example`, `.gitignore` (ignores `.env`, DB file, `evals/results/`).
- [ ] (C) `Makefile`: `seed reset test eval mcp up`.
- [ ] (C) `docker-compose.yml`: n8n + Mailpit (+ service placeholder).
- [ ] (C) GitHub Actions: lint + types + tests. **No live LLM calls.**
- [ ] (C) `CLAUDE.md`, `docs/PLAN.md`, `docs/PROGRESS.md`, MIT `LICENSE`, README stub.
- [x] Company name: "Courtside Hospitality" collided with real businesses → renamed to the invented
      placeholder **Suiteside Hospitality**.

**Checkpoint:** CI green; `make test` passes; `make seed`/`make reset` run without error (they
create/reset an empty SQLite file — real seed data arrives in M1).

---

## M1 — Domain + MCP read tools

Goal: Claude can answer staff questions through narrow, well-described read tools.

- [ ] (C) SQLAlchemy 2 models for all tables (venues, events, inventory, accounts, employees,
      requests, orders, compliance_rules, runs, audit_log).
- [ ] (C) Seed generator (fixed seed): ~6 venues, ~40 events / 90 days, ~1,500 seats, ~30 accounts
      (2–3 government), ~25 employees with managers. `reset` command.
- [x] (D) Inventory operations (hold/assign state machine) — Doruk's piece; Claude specced the
      interface + tests, Doruk + Claude implemented. All-or-nothing transitions, 12 tests green.
- [ ] (C) Audit-log helper used by every mutation.
- [ ] (C) **Thin vertical slice first:** one MCP read tool (`list_events`) over stdio, verified live
      in **MCP Inspector** (`npx @modelcontextprotocol/inspector`) — a no-LLM web UI to call tools
      directly — then an optional "talk to it" check via Claude Code. (Claude Desktop not required.)
      De-risks the MCP plumbing before building the rest.
- [x] (C) Remaining read tools: `check_allocation`, `get_account`, `lookup_order`,
      `list_pending_approvals` — all built over domain queries, with `runs` telemetry. `list_events`
      gained a `city` filter; `check_allocation` returns dollar totals. Sample orders/requests
      seeded so the order/approval tools have data.
- [x] (C) `evals/mcp_questions.jsonl` drafted — 10 questions across all 5 tools. **Doruk to review
      expected answers** (labels are human-owned).

**Checkpoint:** all 5 tools built and manually verified. The *measured* 10-question checkpoint (run
through Claude, scored) lands with the eval runner — see M2 and `evals/README.md`.

---

## M2 — Intake

Goal: free text → validated structured request, measured.

- [x] (C) `TicketRequest` + `ExtractedRequest` Pydantic v2 schemas (model output can't emit IDs).
- [x] (C) Extraction via Anthropic `messages.parse`; model/prompt-version from config; cost pricing.
- [x] (D) **Resolution logic** — difflib fuzzy event/account match, date-hint narrowing, ambiguity
      detection. Built together with explanation; 8 tests.
- [x] (C) Validation + re-ask loop (max 2 retries; escalate to strong model on 3rd attempt).
- [x] (C) Run logging on every step (tokens, cost, latency, outcome) via `record_run`.
- [x] (C) Model fully mocked in tests; deterministic fixtures.
- [x] (C) Eval scoring rubric fixed in `evals/README` (exact for IDs/quantity; ambiguity recall).
- [x] (C) `evals/requests.jsonl` — grounded slice across all categories (started at 17, grown to 30
      in M4), with `tier` and seed-grounded `decision` labels; eval runner (`make eval`) seeds a
      pinned DB + clock, runs intake, scores extraction/resolution + diagnostics. **Doruk reviews
      labels.**

**Checkpoint: MET — on the golden set (now 30 cases, haiku): field accuracy 100% (90/90), tier
accuracy 100%, blocking-ambiguity recall 100%, ~$0.0060 total (~$0.0002/request).** The model's
false-flag rate is 100% (flags every request): written up in `evals/NOTES.md`, and the reason the M3
auto-approve gate reads structured state, not free-text flags. The grounded `decision` labels are
now verified against the rules engine in CI (`tests/test_rules.py`).

---

## M3 — Approval tokens + write tools + rules + orchestration

Goal: the guardrail seam, then end-to-end flow. Token work is pulled to the front of this milestone.

- [x] (C) `approvals` table (token, request_id, action, params, expires_at, used). *(schema was in
      M1; token logic lands here.)*
- [x] (D→C) `verify_approval_token(...)` + `mint` / `consume` in `domain/approval_tokens.py` — the
      five checks (valid / expired / wrong request / action mismatch / used) are tested. *Doruk
      asked Claude to implement rather than hand-implement; tests were written to the same spec.*
- [x] (C) Token minting (`mint_approval_token`) — same opaque single-use token for `auto_approve`
      and manual approval; `created_by` records who authorized it.
- [x] (C) MCP write tools `reserve_tickets`, `assign_guest` (`domain/writes.py`) — verify a token
      first, refuse without mutating ({"ok": false, …}) when it's missing/invalid, append to
      `audit_log` on success. "Zero writes without a token" is covered by tests.
- [x] (D→C) **Rules engine** (`domain/rules.py`: pure `decide` + `evaluate_request`) — a unit test
      per rule, plus an integration test replaying all 17 grounded eval labels. Gates on structured
      state, not the model's flags; limits loaded from the `compliance_rules` table.
- [x] (C) FastAPI endpoints — thin adapters over the orchestrator: `POST /intake`,
      `POST /requests/{id}/approve`·`/reject`, read-only `POST /rules`, `GET /requests/{id}` (status
      + orders + runs). No bare `/allocate`: allocation needs a minted token and only happens inside
      the orchestrator, so the manual trigger is `approve`. `get_db_path`/`get_client`/`get_now` are
      overridable deps (temp DB, mocked model, pinned clock). `make api`. 7 tests.
- [x] (C) Python orchestrator (source of truth): `submit_request` (intake → rules → branch) +
      `approve_request` / `reject_request` (manager resume). Auto-approve fulfills in one call;
      needs-approval parks and writes nothing; reject is the hard stop; a manager cannot approve a
      reject. Notify is an injected sink (Mailpit sender lands with n8n). 8 tests.
- [x] (C) Fallback approval page (minimal UI) — server-rendered queue + per-request detail with
      Approve/Reject. Holds no logic: the buttons POST to the same `/approve`·`/reject` JSON
      endpoints (inline fetch), so there's one approval path. Simple acting-as identity. 4 tests.
- [x] (C) Notify sender — best-effort Mailpit SMTP notifier (`ticketdesk/notify.py`), injected into
      the orchestrator via the API's `get_notifier`; requester emails on fulfil/reject, approvals
      inbox gets the approval-page link. stdlib only. 4 tests.
- [deferred] (C/D) n8n workflow calling the FastAPI endpoints. The click-by-click setup guide is
      written (`n8n/README.md`) and the stack runs (`make up`), but building + exporting the
      `workflow.json` is **deferred** — it's an optional no-code showcase, and the architecture it
      would demonstrate (one domain layer behind the HTTP endpoints) is already proven by the
      FastAPI front door + orchestrator + the end-to-end scenarios. Can be built later from the guide.
- [x] (C) `evals/scenarios.yaml` — 20 end-to-end scenarios driving the real orchestrator against
      the pinned seed+clock (model stubbed), asserting final DB state. Run in CI
      (`tests/test_scenarios.py`), not just `make eval`, so the checkpoint guards every commit.
      Covers all three decision branches, both manager actions, triage (tier/account unknown), and
      the token-backed guardrail. Caught a real bug: `reject_request` wasn't committing. **Doruk
      reviews labels.**

**Checkpoint: MET** — 20 end-to-end scenarios pass in CI; the invariant "every order is backed by a
spent reserve token, and parked/rejected requests move zero seats" is asserted per scenario.

---

### Cross-cutting: system diagram (Doruk requested)

- [x] (C) A **living architecture diagram** — `docs/ARCHITECTURE.md`, Mermaid (renders on GitHub):
      system context, request lifecycle, seat state machine, data-model ERD, and domain-function
      map, marked built vs planned. Update it as components land.
- [x] (C) A **polished/interactive version** — `docs/architecture.html`, a self-contained page
      (no external deps, light/dark) with a clickable request lifecycle, the two-front-doors map, and
      the measured numbers. Linked from the README.
- [ ] (C, optional) A **basic end-user web frontend** (a simple ticket-desk screen) — a nice-to-have
      in M4, explicitly **not** the portfolio centerpiece (the conversational + Slack UX is). Build
      only if time allows after the measured deliverables.

## M4 — Measure + show

Goal: a stranger can clone, `make up`, and run the demo from the README.

- [x] (C) `metrics` CLI (`make metrics`): requests processed, auto-approve + human-in-the-loop rate,
      model cost/request, intake p50/p95 latency (from the DB) + latest golden-set accuracy (from
      evals/results). 4 tests.
- [ ] (C) README: architecture diagram, measured numbers, how to run, limitations, and a "where this
      would connect" note (Salesforce / Concur / voice / real venues — not built).
- [x] (C) 60-second demo script — `docs/DEMO.md`: a deterministic no-model spine (seeded approval →
      manager approve → metrics) plus natural-language opener; every command verified to run.
- [x] (C) Size up the eval sets to the full targets: **30 requests** (90/90 fields, 100% on the
      latest `make eval`), **10 MCP questions**, **20 scenarios**. New request cases grounded against
      the seed (decision + resolution verified deterministically before the real-model run).

**Checkpoint:** stranger clone → `make up` → demo runs from the README.

---

## Deferred / out of scope

Real payments, real venue integrations, real email (Mailpit only), full auth (simple acting-as
identity only), a polished front end, MCP streamable-HTTP transport (post-M4), Salesforce/Concur/
voice (README mention only).

### Known limitations to harden later

- **Seat-hold concurrency.** The inventory ops are all-or-nothing within a single transaction, but
  do not yet guard against two simultaneous requests racing for the same seat (no row-level locking
  / retry). Fine for the demo (SQLite, single process); revisit with `SELECT ... FOR UPDATE` or
  optimistic retry when moving toward Postgres/production. Note it in the README limitations (M4).
