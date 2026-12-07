"""Spec for the FastAPI front door.

Thin adapters over the orchestrator, so these tests check the HTTP contract (shapes, status codes,
the guardrail surfaced over HTTP) rather than re-testing the rules. The model is mocked via a
dependency override and the clock is pinned, so decisions are deterministic.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ticketdesk.api.app import create_app
from ticketdesk.api.deps import get_client, get_db_path, get_notifier, get_now
from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import Request, RequestSource, RequestStatus, SeatTier
from ticketdesk.db.seed import generate
from ticketdesk.intake.schema import ExtractedRequest

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
REQUESTER = "ava.reyes@suiteside.example"
EVENT = "Los Angeles Monarchs vs Westport Condors"  # evt_0033
EVENT_ID = "evt_0033"


class _FakeClient:
    """A model that always extracts the configured request; exact names resolve in the seed."""

    def __init__(self) -> None:
        self._extraction = ExtractedRequest(event_query=EVENT, quantity=2, tier=SeatTier.lower_bowl)
        self.messages = SimpleNamespace(parse=self._parse)

    def set(self, *, account: str, quantity: int, tier: SeatTier) -> None:
        self._extraction = ExtractedRequest(
            event_query=EVENT, account_name=account, quantity=quantity, tier=tier
        )

    def _parse(self, **kwargs: Any) -> Any:
        return SimpleNamespace(
            parsed_output=self._extraction,
            usage=SimpleNamespace(input_tokens=80, output_tokens=15),
        )


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SEED_BASE_DATE", "2026-12-01")
    path = tmp_path / "api.db"
    create_schema(path)
    with session_factory(path)() as session:
        generate(session)

    fake = _FakeClient()
    app = create_app()
    app.state.fake = fake  # let tests reconfigure the extraction
    app.state.db_path = path  # let tests insert fixtures directly
    app.dependency_overrides[get_db_path] = lambda: path
    app.dependency_overrides[get_client] = lambda: fake
    app.dependency_overrides[get_now] = lambda: NOW
    app.dependency_overrides[get_notifier] = lambda: None  # no SMTP in tests
    yield TestClient(app)


def _intake(client: TestClient, *, account: str, quantity: int, tier: SeatTier) -> dict[str, Any]:
    client.app.state.fake.set(account=account, quantity=quantity, tier=tier)  # type: ignore[attr-defined]
    resp = client.post(
        "/intake",
        json={"raw_text": "(test)", "requester_email": REQUESTER, "source": "email"},
    )
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    return data


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_intake_auto_approve_fulfills(client: TestClient) -> None:
    body = _intake(client, account="Acme Corp", quantity=2, tier=SeatTier.lower_bowl)
    assert body["decision"]["kind"] == "auto_approve"
    assert body["status"] == "allocated"  # reserved; no guests extracted to assign
    assert body["order_id"] is not None
    assert len(body["seat_ids"]) == 2

    detail = client.get(f"/requests/{body['request_id']}").json()
    assert detail["status"] == "allocated"
    assert len(detail["orders"]) == 1
    assert detail["orders"][0]["approval_kind"] == "auto"
    steps = {r["step"] for r in detail["runs"]}
    assert {"intake_extract", "resolve", "rules", "allocate"} <= steps


def test_intake_needs_approval_then_approve(client: TestClient) -> None:
    parked = _intake(client, account="City of Harbor", quantity=2, tier=SeatTier.lower_bowl)
    assert parked["decision"]["kind"] == "needs_approval"
    assert parked["status"] == "needs_approval"
    assert parked["order_id"] is None

    rid = parked["request_id"]
    resp = client.post(f"/requests/{rid}/approve", json={"approved_by": "emp_002"})
    assert resp.status_code == 200, resp.text
    approved = resp.json()
    assert approved["status"] == "allocated"

    detail = client.get(f"/requests/{rid}").json()
    assert detail["orders"][0]["approval_kind"] == "manager"
    assert detail["orders"][0]["approved_by"] == "emp_002"


def test_intake_reject(client: TestClient) -> None:
    body = _intake(client, account="Pinnacle Robotics", quantity=18, tier=SeatTier.lower_bowl)
    assert body["decision"]["kind"] == "reject"
    assert body["status"] == "rejected"
    assert body["order_id"] is None


def test_rules_endpoint_is_read_only(client: TestClient) -> None:
    parked = _intake(client, account="City of Harbor", quantity=2, tier=SeatTier.lower_bowl)
    rid = parked["request_id"]

    decision = client.post("/rules", json={"request_id": rid}).json()
    assert decision["kind"] == "needs_approval"
    assert any(r["code"] == "government_account" for r in decision["reasons"])

    # read-only: status is unchanged by asking the rules
    assert client.get(f"/requests/{rid}").json()["status"] == "needs_approval"


def test_approve_refuses_unknown_request(client: TestClient) -> None:
    resp = client.post("/requests/req_nope/approve", json={"approved_by": "emp_002"})
    assert resp.status_code == 409
    assert "no such request" in resp.json()["detail"]


def test_reject_endpoint_declines(client: TestClient) -> None:
    parked = _intake(client, account="City of Harbor", quantity=2, tier=SeatTier.lower_bowl)
    rid = parked["request_id"]
    resp = client.post(f"/requests/{rid}/reject", json={"rejected_by": "emp_002", "reason": "no"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "rejected"
    assert client.get(f"/requests/{rid}").json()["orders"] == []


# --- fallback approval page -----------------------------------------------------------------------


def test_approval_queue_lists_parked_requests(client: TestClient) -> None:
    parked = _intake(client, account="City of Harbor", quantity=2, tier=SeatTier.lower_bowl)
    _intake(client, account="Acme Corp", quantity=2, tier=SeatTier.lower_bowl)  # auto, not parked

    page = client.get("/approvals")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert parked["request_id"] in page.text  # the parked one is listed
    assert "Approvals queue" in page.text


def test_approval_detail_shows_reasons_and_controls(client: TestClient) -> None:
    parked = _intake(client, account="City of Harbor", quantity=2, tier=SeatTier.lower_bowl)
    page = client.get(f"/approvals/{parked['request_id']}")
    assert page.status_code == 200
    assert "government accounts require manual review" in page.text
    assert "Approve" in page.text and "Reject" in page.text
    # the page posts to the real JSON endpoint — one approval path
    assert f"/requests/{parked['request_id']}/" in page.text


def test_approval_detail_hides_controls_when_not_parked(client: TestClient) -> None:
    done = _intake(client, account="Acme Corp", quantity=2, tier=SeatTier.lower_bowl)  # allocated
    page = client.get(f"/approvals/{done['request_id']}")
    assert page.status_code == 200
    assert "nothing to do" in page.text


def test_approval_detail_404_for_unknown(client: TestClient) -> None:
    assert client.get("/approvals/req_nope").status_code == 404


# --- approve error handling (regression: these must be clean 4xx, never a 500) --------------------


def _add_parked(client: TestClient, rid: str, parsed: dict[str, Any]) -> None:
    with session_factory(client.app.state.db_path)() as session:  # type: ignore[attr-defined]
        session.add(
            Request(
                id=rid, raw_text="(x)", source=RequestSource.email,
                requester_email="ava.reyes@suiteside.example", requester_id="emp_001",
                parsed_json=parsed, status=RequestStatus.needs_approval,
            )
        )
        session.commit()


def test_approve_unresolved_request_refuses_cleanly(client: TestClient) -> None:
    # Valid ticket shape but no resolved ids/tier -> can't allocate. Must be a clean refusal.
    _add_parked(client, "req_unres", {"event_query": "the game", "quantity": 2})
    resp = client.post("/requests/req_unres/approve", json={"approved_by": "emp_002"})
    assert resp.status_code == 409
    assert "resolved" in resp.json()["detail"].lower()
    assert client.get("/requests/req_unres").json()["orders"] == []  # nothing allocated


def test_approve_malformed_parsed_json_returns_422(client: TestClient) -> None:
    # The shape the seeded sample requests use (account_id, no event_query) isn't a valid ticket.
    _add_parked(client, "req_bad", {"quantity": 4, "account_id": "acct_0001"})
    resp = client.post("/requests/req_bad/approve", json={"approved_by": "emp_002"})
    assert resp.status_code == 422  # not a 500
    assert "ticket" in resp.json()["detail"].lower()
