# 60-second demo

The story: *an employee asks in plain English → the system structures and validates it → runs
compliance rules in code → auto-approves the safe ones and escalates the rest to a manager →
allocates seats only behind a single-use token → and logs every run so it's all measured.*

This runbook has a **reliable spine** that needs no model and no API key (seeded data + the approval
page + metrics), plus an **opener** that shows natural language going in (needs `ANTHROPIC_API_KEY`).

---

## One-time setup (before the clock)

```bash
uv sync                 # install
cp .env.example .env    # then add ANTHROPIC_API_KEY for the natural-language beats
make seed               # build the synthetic DB (fictional: Suiteside Hospitality)
make up                 # start Mailpit (:8025) + n8n (:5678) in Docker
make api                # FastAPI on :8000 — leave running in its own terminal
```

Open two browser tabs: **Mailpit** <http://localhost:8025> and the **approval queue**
<http://localhost:8000/approvals>.

---

## The run (≈60 seconds)

### 1 · "It reads the desk in plain English." (0:00–0:15) — opener, uses the model
In a Claude session with the MCP server added (see the README), ask:

> *"What basketball games are coming up, and how many lower-bowl seats are left?"*

Claude picks the right read tool (`list_events` / `check_allocation`) and answers from the DB — no
SQL, no writes. This is the conversational front door.

### 2 · "A request comes in and the rules triage it." (0:15–0:30)
Fire a government-account request at the HTTP front door (uses the model to extract + resolve):

```bash
curl -s -X POST http://localhost:8000/intake \
  -H 'Content-Type: application/json' \
  -d '{"raw_text":"2 lower-bowl seats for City of Harbor at the Monarchs game",
       "requester_email":"ava.reyes@suiteside.example"}' | python3 -m json.tool
```

→ `"status": "needs_approval"`, reason `government_account`, **`order_id: null`** — nothing was
allocated. An approval email lands in **Mailpit**.

> **No API key?** Skip the curl — the seed already includes parked requests. Just refresh the
> **approval queue** tab; `req_0001` (Acme) is waiting.

### 3 · "A manager approves — one click, one single-use token." (0:30–0:45)
In the **approval queue**, open a pending request, type an approver id (`emp_002`), click **Approve**.

→ the page shows *"Done — request is now allocated."* Behind it: a single-use token was minted, the
seats were held through the token-gated write path, and the mutation was written to the audit log.
(Click **Reject** instead and nothing moves — the request just closes as rejected.)

### 4 · "The one hard stop can't be waived." (0:45–0:52)
```bash
curl -s -X POST http://localhost:8000/intake \
  -H 'Content-Type: application/json' \
  -d '{"raw_text":"18 lower-bowl seats for Pinnacle Robotics at the Monarchs game",
       "requester_email":"ava.reyes@suiteside.example"}' | python3 -m json.tool
```

→ `"status": "rejected"`, reason `annual_limit_exceeded` — over the $20k annual cap, the one
decision a manager cannot approve past.

### 5 · "And it's all measured." (0:52–0:60)
```bash
make metrics
```

→ requests processed, auto-approve rate, model cost/request, intake latency p50/p95, and the latest
golden-set accuracy (field **100%**, seat-tier **100%**, blocking-recall **100%**).

---

## The guardrail, as a one-liner (optional)

"No seats move without a valid approval token" isn't a claim — it's enforced and tested. Show a write
refusing when handed a bogus token, via the MCP Inspector (`reserve_tickets` with
`token: "nope"`) → `{"ok": false, "error": "..."}`, or point at the CI suite:

```bash
uv run pytest tests/test_scenarios.py -q    # 20 end-to-end scenarios assert final DB state
```

Each scenario asserts that every order is backed by a *spent* reserve token and that parked or
rejected requests moved zero seats.

---

## Reset between runs

```bash
make reset     # rebuild the DB to its clean seeded state
make down      # stop the Docker stack when done
```
