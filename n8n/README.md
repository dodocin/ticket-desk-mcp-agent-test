# n8n showcase workflow

n8n here is a **showcase**, not the brain. The real orchestration lives in the Python orchestrator
behind the FastAPI service (`src/ticketdesk/domain/orchestrator.py`); this workflow just *calls* the
same HTTP endpoints, to demonstrate the no-code automation skill. Every real decision (intake,
rules, the token gate) happens behind `/intake` — n8n never sees business logic.

```
Webhook (email/form in)  ─▶  HTTP POST /intake  ─▶  IF decision.kind == "needs_approval"
                                                         ├─ true  ─▶  Email (Mailpit): link to approval page
                                                         └─ false ─▶  No-op (auto_approve already fulfilled,
                                                                      or reject already closed — the API
                                                                      emailed the requester itself)
```

## What you need to do (one-time, ~15 min)

### 1. Start the stack and the API

```bash
make up            # starts n8n (:5678) and Mailpit (:8025 web, :1025 SMTP)
make seed          # build the synthetic DB (if you haven't)
make api           # FastAPI on :8000 — leave this running in its own terminal
```

- n8n editor: <http://localhost:5678> (create a local owner account on first run).
- Mailpit inbox: <http://localhost:8025> (every notification email lands here).

**Networking note:** n8n runs in Docker, the API runs on your host. From inside the n8n container,
your host is `http://host.docker.internal:8000` (works on Docker Desktop for Mac/Windows). Use that
host in the HTTP node below — not `localhost`, which would mean the container itself.

### 2. Build the workflow in the n8n editor

Create a new workflow and add these nodes:

1. **Webhook** (trigger)
   - HTTP Method: `POST`
   - Path: `ticket-intake`
   - Respond: `Using 'Respond to Webhook' node` (or `Immediately` for a quick demo).
   - This gives you a test URL like `http://localhost:5678/webhook-test/ticket-intake`.

2. **HTTP Request** — call intake
   - Method: `POST`
   - URL: `http://host.docker.internal:8000/intake`
   - Body Content Type: `JSON`
   - JSON body (expressions on, map from the webhook payload):
     ```
     {
       "raw_text": {{ $json.body.raw_text }},
       "requester_email": {{ $json.body.requester_email }},
       "source": "form"
     }
     ```
   - The response has `status`, `decision.kind`, `order_id`, `seat_ids`.

3. **IF** — branch on the decision
   - Condition (string): `{{ $json.decision.kind }}` **equals** `needs_approval`.

4. **Email** (on the IF *true* branch) — notify a manager via Mailpit
   - Use the **Send Email** node with SMTP credentials:
     - Host: `mailpit`  ·  Port: `1025`  ·  SSL/TLS: off  ·  (no user/password)
     - (From inside the container, Mailpit is reachable by its compose service name `mailpit`.)
   - To: `approvals@suiteside.example`  ·  From: `ticketdesk@suiteside.example`
   - Subject: `Approval needed: {{ $json.request_id }}`
   - Text:
     ```
     A request needs review ({{ $json.decision.reasons[0].detail }}).
     Decide here: http://localhost:8000/approvals/{{ $json.request_id }}
     ```
   - (The API *also* emails on auto_approve/reject, so the false branch can be a no-op.)

> Note: the Python API already sends its own pending-approval email (see `src/ticketdesk/notify.py`).
> This n8n Email node is the *showcase* equivalent — it shows the same step as a visible node. Having
> both is fine for the demo; if you want exactly one email, point the API notifier at a different
> inbox or disable one side.

### 3. Test it

With the workflow **active** (or in "Listen for test event" mode), fire a request at the webhook:

```bash
curl -X POST http://localhost:5678/webhook-test/ticket-intake \
  -H 'Content-Type: application/json' \
  -d '{"raw_text":"Need 2 lower-bowl seats for City of Harbor for the Monarchs game",
       "requester_email":"ava.reyes@suiteside.example"}'
```

- Check the n8n execution ran green.
- Check Mailpit (<http://localhost:8025>) for the approval email.
- Open the link in the email → the fallback approval page → click Approve → the request allocates.

An auto-approve example (Acme, small order) should fulfill with no approval email — just the
requester's confirmation in Mailpit.

### 4. Export the workflow

Workflow menu (top-right `⋯`) → **Download**. Save the file as `n8n/workflow.json` in this repo and
commit it. That export is what a stranger imports to reproduce the demo.

## Troubleshooting

- **HTTP node can't reach the API:** confirm `make api` is running, and that you used
  `host.docker.internal`, not `localhost`, in the node URL.
- **No email in Mailpit:** the Send Email node's SMTP host must be `mailpit` (service name), port
  `1025`, TLS off.
- **Webhook 404:** a *test* URL (`/webhook-test/...`) only listens while the editor is in "Listen"
  mode; the *production* URL (`/webhook/...`) needs the workflow toggled Active.
