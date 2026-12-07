# Architecture

A living map of the Ticket Desk Agent. Diagrams are Mermaid (they render on GitHub). This grows as
components land; **solid/✓ = built today, dashed/🚧 = planned.**

Company is fictional (**Suiteside Hospitality**); all data synthetic.

---

## 1. System context — one domain layer, two front doors

All business logic lives in pure-Python `domain/`. The FastAPI service and the MCP server are thin
adapters over it, so nothing is duplicated between what n8n calls and what Claude calls.

```mermaid
flowchart LR
    subgraph entry["Entry points"]
        n8n["n8n workflow<br/>🚧 planned"]
        claude["Claude via MCP<br/>(Inspector / Claude Code) ✓"]
    end

    api["FastAPI service<br/>/intake /rules approve/reject ✓"]
    mcp["MCP server (stdio)<br/>5 read + 2 write tools ✓<br/>+ 3 example prompts ✓"]
    domain["domain/ + intake — pure Python<br/>events, inventory, intake ✓<br/>rules, tokens, writes, orchestrator ✓"]
    db[("SQLite<br/>12 tables ✓ · seeded ✓")]

    n8n --> api
    claude --> mcp
    api --> domain
    mcp --> domain
    domain --> db

    classDef built fill:#dcfce7,stroke:#16a34a,color:#14532d;
    classDef planned fill:#f1f5f9,stroke:#94a3b8,color:#475569,stroke-dasharray:5 3;
    class claude,mcp,domain,db,api built;
    class n8n planned;
```

---

## 2. Request lifecycle — the pipeline

How one request flows from free text to allocated seats. Rules are deterministic code; the model
only extracts and flags. Writes require a single-use approval token.

```mermaid
flowchart TD
    A["Employee request<br/>(email / form) 🚧"] --> B["intake: parse + resolve ✓"]
    B --> C{"rules: deterministic ✓"}
    C -->|auto_approve| D["mint approval token ✓"]
    C -->|needs_approval| E["manager approves<br/>(fallback page ✓ / Slack 🚧)"]
    E --> D
    C -->|reject| X["rejected ✓"]
    D --> F["reserve_tickets → hold_seats ✓"]
    F --> G["assign_guest → assign_seats ✓"]
    G --> H["notify requester (Mailpit) ✓"]
    H --> Z["closed ✓"]

    classDef built fill:#dcfce7,stroke:#16a34a,color:#14532d;
    classDef planned fill:#f1f5f9,stroke:#94a3b8,color:#475569,stroke-dasharray:5 3;
    class B,C,D,E,F,G,H,X,Z built;
    class A planned;
```

> The rules engine, the single-use approval token, the token-gated write tools (`reserve_tickets` /
> `assign_guest`, which call `hold_seats` / `assign_seats` and append to `audit_log`), and the
> **Python orchestrator** that strings them together (`submit_request` / `approve_request` /
> `reject_request`) are built and tested, the FastAPI front door exposes them over HTTP, and the
> fallback approval page gives a manager a UI over the same endpoints. What remains in M3 is the
> Mailpit notify sender and the n8n showcase.

---

## 3. Seat state machine (built ✓)

The core inventory logic — every transition is all-or-nothing (validate every seat first, then
mutate), so a conflict never leaves a half-done hold.

```mermaid
stateDiagram-v2
    [*] --> available
    available --> held: hold_seats (set order_id)
    held --> assigned: assign_seats
    held --> available: release_seats (clear order_id)
```

---

## 4. Data model (all 12 tables built ✓)

```mermaid
erDiagram
    VENUES ||--o{ EVENTS : hosts
    EVENTS ||--o{ INVENTORY : "has seats"
    EVENTS ||--o{ ORDERS : "for"
    EMPLOYEES ||--o{ EMPLOYEES : manages
    EMPLOYEES ||--o{ ACCOUNTS : owns
    EMPLOYEES ||--o{ REQUESTS : requests
    REQUESTS ||--o{ ORDERS : produces
    ACCOUNTS ||--o{ ORDERS : "billed to"
    ORDERS ||--o{ ORDER_GUESTS : "seats guests"
    ORDERS ||--o{ INVENTORY : "holds / assigns"
    INVENTORY ||--o{ ORDER_GUESTS : "seat of"
    REQUESTS ||--o{ APPROVALS : authorizes
    REQUESTS ||--o{ RUNS : "logs"

    VENUES {
        string id PK
        string name
        string city
        string timezone "IANA"
    }
    EVENTS {
        string id PK
        string venue_id FK
        string name
        datetime starts_at "UTC"
        enum category
    }
    INVENTORY {
        string id PK
        string event_id FK
        string order_id FK "null until held"
        enum tier
        int face_value "cents"
        enum status "available/held/assigned"
    }
    ACCOUNTS {
        string id PK
        string owner_employee_id FK
        string industry
        bool is_government
        int annual_gift_total "cents"
    }
    EMPLOYEES {
        string id PK
        string manager_id FK "self-ref, nullable"
        string email
        string team
        int approval_limit "cents"
    }
    REQUESTS {
        string id PK
        string requester_id FK "nullable"
        string raw_text
        json parsed_json
        enum status
        datetime created_at
    }
    ORDERS {
        string id PK
        string request_id FK
        string account_id FK
        string event_id FK
        enum approval_kind "auto/manager"
        enum status
    }
    ORDER_GUESTS {
        string id PK
        string order_id FK
        string seat_id FK "nullable"
        string guest_name
    }
    COMPLIANCE_RULES {
        string id PK
        enum kind
        json params_json
    }
    APPROVALS {
        string id PK
        string request_id FK
        string token "opaque, unique"
        enum action "reserve/assign"
        datetime expires_at
        bool used "single-use"
    }
    RUNS {
        string id PK
        string request_id FK "nullable"
        enum step
        float cost_usd
        int latency_ms
        bool human_fixed
    }
    AUDIT_LOG {
        string id PK
        datetime at
        string actor
        string action
        json before_json
        json after_json
    }
```

> `COMPLIANCE_RULES` and `AUDIT_LOG` have no foreign keys — rules are looked up by `kind`, and the
> audit log references entities by a free-text `entity` string so it can record anything.

---

## 5. Domain functions and the tools over them

What exists today, and which MCP tool each backs.

| module | function | what it does | status | exposed via |
|---|---|---|---|---|
| `domain/events` | `list_events(...)` | events by date/venue/category, with availability counts | ✓ | MCP `list_events` ✓ |
| `domain/inventory` | `count_available` | count available seats for an event/tier | ✓ | (read tools) |
| `domain/inventory` | `available_seats` | the available seats, ordered | ✓ | (read tools) |
| `domain/inventory` | `find_block` | first N available seats, or none | ✓ | (`check_allocation`) |
| `domain/allocation` | `check_allocation` | availability + dollar total for a block | ✓ | `check_allocation` ✓ |
| `domain/accounts` | `get_account` | account summary by id / name | ✓ | `get_account` ✓ |
| `domain/orders` | `lookup_order` | order status, seats, guests, approver | ✓ | `lookup_order` ✓ |
| `domain/approvals` | `list_pending_approvals` | a manager's pending requests | ✓ | `list_pending_approvals` ✓ |
| `domain/inventory` | `hold_seats` | available → held (+order), atomic | ✓ | `reserve_tickets` ✓ |
| `domain/inventory` | `assign_seats` | held → assigned, atomic | ✓ | `assign_guest` ✓ |
| `domain/inventory` | `release_seats` | held → available (clear order), atomic | ✓ | (cancel / expiry) 🚧 |
| `intake/extract` | `extract_request` | text → ExtractedRequest (structured output) + cost | ✓ | intake ✓ |
| `intake/resolve` | `resolve_request` | difflib event/account match, ambiguities | ✓ | intake ✓ |
| `intake/service` | `run_intake` | extract → resolve → persist, re-ask, run logging | ✓ | intake ✓ |
| `metrics/eval` | `make eval` | score intake accuracy on the golden set | ✓ | CLI ✓ |
| `domain/rules` | `decide` / `evaluate_request` | deterministic decision + reasons[] | ✓ | orchestrator / `POST /rules` 🚧 |
| `domain/approval_tokens` | `mint` / `verify` / `consume` | single-use token mint + check | ✓ | write tools ✓ |
| `domain/writes` | `reserve_tickets` | token-gated hold + order + audit | ✓ | MCP `reserve_tickets` ✓ |
| `domain/writes` | `assign_guests` | token-gated assign + guests + audit | ✓ | MCP `assign_guest` ✓ |
| `domain/audit` | `record_audit` | append-only log of every mutation | ✓ | (all writes) ✓ |
| `domain/orchestrator` | `submit_request` | intake → rules → branch → fulfill (the spine) | ✓ | FastAPI `POST /intake` ✓ |
| `domain/orchestrator` | `approve_request` / `reject_request` | manager resume of a parked request | ✓ | FastAPI `POST /requests/{id}/approve`·`/reject` ✓ |
| `api/app` | `create_app` | FastAPI front door — thin adapters over the orchestrator | ✓ | `make api` ✓ |
| `api/approval_page` | `router` | fallback manager UI — queue + Approve/Reject over the JSON API | ✓ | `GET /approvals` ✓ |
| `notify` | `mailpit_notifier` | best-effort SMTP notifier (Mailpit); injected into the orchestrator | ✓ | API `get_notifier` ✓ |

---

*Last updated: M3 essentially complete — guardrail (rules, approval tokens, token-gated writes +
audit), the Python orchestrator, the FastAPI front door, the fallback approval page, the Mailpit
notify sender, and 20 CI end-to-end scenarios. The n8n no-code showcase is deferred (optional; guide
in n8n/README.md). Next: M4 — metrics CLI, measured README numbers, demo.*
