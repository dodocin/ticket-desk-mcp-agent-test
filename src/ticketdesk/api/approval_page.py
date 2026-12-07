"""The fallback approval page — a minimal manager UI for when n8n/Slack isn't in the loop.

This is intentionally plain: a server-rendered queue of parked requests and a per-request detail
page with Approve / Reject controls. It holds *no* logic of its own — the buttons POST to the same
``/requests/{id}/approve`` and ``/reject`` JSON endpoints that n8n drives, via a few lines of inline
fetch(). So there is still exactly one approval path, and this page is just a thin client over it.

Identity is the demo's simple "acting-as": the manager types their employee id (full auth is out of
scope, noted in PLAN). All request-derived text is HTML-escaped before it reaches the page.
"""

from __future__ import annotations

from html import escape

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from ticketdesk.api.deps import Clock, DbPath
from ticketdesk.db.database import session_factory
from ticketdesk.db.models import Account, Event, Request, RequestStatus
from ticketdesk.domain.rules import evaluate_request
from ticketdesk.intake.schema import TicketRequest

router = APIRouter(prefix="/approvals", tags=["approval UX"])

_STYLE = """
  body { font: 15px/1.5 -apple-system, system-ui, sans-serif; max-width: 720px;
         margin: 2rem auto; padding: 0 1rem; color: #1e293b; }
  h1 { font-size: 1.3rem; } a { color: #2563eb; text-decoration: none; }
  .card { border: 1px solid #e2e8f0; border-radius: 10px; padding: 1rem 1.25rem; margin: 1rem 0; }
  .reason { background: #fef9c3; border-radius: 6px; padding: .3rem .6rem; margin: .25rem 0;
            font-size: .9rem; }
  .muted { color: #64748b; } label { display: block; margin: .75rem 0 .25rem; font-weight: 600; }
  input, textarea { width: 100%; padding: .5rem; border: 1px solid #cbd5e1; border-radius: 6px;
                    font: inherit; box-sizing: border-box; }
  .row { display: flex; gap: .75rem; margin-top: 1rem; }
  button { padding: .6rem 1.1rem; border: 0; border-radius: 6px; font: inherit; font-weight: 600;
           cursor: pointer; }
  .approve { background: #16a34a; color: #fff; } .reject { background: #dc2626; color: #fff; }
  #result { margin-top: 1rem; font-weight: 600; }
"""


def _page(title: str, body: str) -> str:
    return (
        f"<!doctype html><html><head><meta charset='utf-8'><title>{escape(title)}</title>"
        f"<style>{_STYLE}</style></head><body>{body}</body></html>"
    )


@router.get("", response_class=HTMLResponse)
def queue(path: DbPath) -> str:
    """The approval queue: every request currently awaiting a manager."""
    with session_factory(path)() as session:
        parked = list(
            session.scalars(
                select(Request)
                .where(Request.status == RequestStatus.needs_approval)
                .order_by(Request.created_at)
            )
        )
        items = "".join(
            f"<div class='card'><a href='/approvals/{escape(r.id)}'>{escape(r.id)}</a>"
            f"<div class='muted'>{escape(r.requester_email or 'unknown')} — "
            f"{escape((r.raw_text or '')[:90])}</div></div>"
            for r in parked
        )
    body = f"<h1>Approvals queue</h1>{items or '<p class=muted>Nothing awaiting approval.</p>'}"
    return _page("Approvals queue", body)


@router.get("/{request_id}", response_class=HTMLResponse)
def detail(request_id: str, path: DbPath, now: Clock) -> str:
    """One request, its resolved fields, why it needs review, and Approve / Reject controls."""
    with session_factory(path)() as session:
        request = session.get(Request, request_id)
        if request is None:
            raise HTTPException(status_code=404, detail=f"no such request {request_id}")

        status = request.status
        ticket = (
            TicketRequest.model_validate(request.parsed_json) if request.parsed_json else None
        )
        account_name = event_name = None
        reasons_html = ""
        if ticket is not None:
            if ticket.resolved_account_id:
                acct = session.get(Account, ticket.resolved_account_id)
                account_name = acct.name if acct else None
            if ticket.resolved_event_id:
                evt = session.get(Event, ticket.resolved_event_id)
                event_name = evt.name if evt else None
            decision = evaluate_request(
                session, ticket, requester_email=request.requester_email, now=now
            )
            reasons_html = "".join(
                f"<div class='reason'>{escape(r.detail)}</div>" for r in decision.reasons
            )

    fields = ""
    if ticket is not None:
        fields = (
            f"<p><b>Requester:</b> {escape(request.requester_email or 'unknown')}</p>"
            f"<p><b>Account:</b> {escape(account_name or ticket.account_name or '—')}</p>"
            f"<p><b>Event:</b> {escape(event_name or ticket.event_query or '—')}</p>"
            f"<p><b>Quantity:</b> {escape(str(ticket.quantity))} "
            f"<b>Tier:</b> {escape(ticket.tier.value if ticket.tier else '—')}</p>"
        )

    raw = escape((request.raw_text or "").strip())
    if status is RequestStatus.needs_approval:
        controls = _CONTROLS.replace("__RID__", escape(request_id))
    else:
        controls = (
            f"<p class='muted'>This request is <b>{escape(status.value)}</b> — "
            "nothing to do.</p>"
        )

    body = (
        f"<p><a href='/approvals'>&larr; queue</a></p>"
        f"<h1>Request {escape(request_id)}</h1>"
        f"<div class='card'>{fields}<p class='muted'>“{raw}”</p></div>"
        f"<div class='card'><b>Why this needs review</b>{reasons_html or '<p>—</p>'}</div>"
        f"{controls}"
    )
    return _page(f"Request {request_id}", body)


# The only client-side logic: POST to the same JSON endpoints n8n uses, then report the outcome.
_CONTROLS = """
  <div class='card'>
    <label for='who'>Your employee id</label>
    <input id='who' placeholder='emp_002'>
    <label for='reason'>Reason (for a rejection)</label>
    <textarea id='reason' rows='2' placeholder='optional'></textarea>
    <div class='row'>
      <button class='approve' onclick="act('approve')">Approve</button>
      <button class='reject' onclick="act('reject')">Reject</button>
    </div>
    <div id='result'></div>
  </div>
  <script>
    async function act(kind) {
      const who = document.getElementById('who').value.trim();
      const out = document.getElementById('result');
      if (!who) { out.textContent = 'Enter your employee id first.'; return; }
      const body = kind === 'approve'
        ? { approved_by: who }
        : { rejected_by: who, reason: document.getElementById('reason').value };
      out.textContent = 'Working…';
      try {
        const resp = await fetch('/requests/__RID__/' + kind, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        let data = {};
        try { data = await resp.json(); } catch (e) { /* non-JSON error body */ }
        out.textContent = resp.ok
          ? 'Done — request is now ' + (data.status || 'updated') + '.'
          : 'Refused (' + resp.status + '): ' + (data.detail || resp.statusText || 'error');
      } catch (e) {
        out.textContent = 'Error reaching the server: ' + e.message;
      }
    }
  </script>
"""
