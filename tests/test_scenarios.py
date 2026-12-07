"""End-to-end scenario suite — the M3 checkpoint, run in CI.

Drives the real orchestrator over every case in ``evals/scenarios.yaml`` against the pinned seed +
clock, with the model stubbed per scenario, and asserts the final DB state. The invariant that
matters most: a parked or rejected request moves zero seats, and every order that *does* exist is
backed by a spent approval token — "no writes without approval", proven as data.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import Approval, ApprovalAction, Order, Request, RequestSource
from ticketdesk.db.seed import generate
from ticketdesk.domain.orchestrator import approve_request, reject_request, submit_request
from ticketdesk.domain.rules import DecisionKind
from ticketdesk.intake.schema import ExtractedRequest
from ticketdesk.metrics.eval import EVAL_NOW, EVAL_SEED_DATE

SCENARIOS_PATH = Path("evals/scenarios.yaml")
_SCENARIOS: list[dict[str, Any]] = yaml.safe_load(SCENARIOS_PATH.read_text())


class _FakeClient:
    def __init__(self, extraction: ExtractedRequest) -> None:
        self.messages = SimpleNamespace(parse=lambda **kw: SimpleNamespace(
            parsed_output=extraction, usage=SimpleNamespace(input_tokens=80, output_tokens=15)
        ))


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    monkeypatch.setenv("SEED_BASE_DATE", EVAL_SEED_DATE)
    path = tmp_path / "scenario.db"
    create_schema(path)
    factory = session_factory(path)
    with factory() as s:
        generate(s)
    with factory() as s:
        yield s


def _extraction(extract: dict[str, Any]) -> ExtractedRequest:
    return ExtractedRequest(
        event_query=extract["event_query"],
        account_name=extract.get("account_name"),
        quantity=extract.get("quantity"),
        tier=extract.get("tier"),
        guest_names=extract.get("guests", []),
    )


def _seats_moved(session: Session, request_id: str) -> int:
    """Seats held or assigned for this request — the sum across its orders."""
    orders = list(session.scalars(select(Order).where(Order.request_id == request_id)))
    return sum(len(o.seats) for o in orders)


def _assert_token_backed(session: Session, request_id: str) -> None:
    """Every order for a request must be backed by a spent reserve token (the guardrail)."""
    orders = list(session.scalars(select(Order).where(Order.request_id == request_id)))
    if not orders:
        return
    used = session.scalars(
        select(Approval).where(
            Approval.request_id == request_id,
            Approval.action == ApprovalAction.reserve,
            Approval.used.is_(True),
        )
    ).first()
    assert used is not None, f"{request_id} has an order but no spent reserve token"


@pytest.mark.parametrize("scenario", _SCENARIOS, ids=[s["id"] for s in _SCENARIOS])
def test_scenario(session: Session, scenario: dict[str, Any]) -> None:
    client = _FakeClient(_extraction(scenario["extract"]))
    result = submit_request(
        session,
        raw_text=scenario["description"],
        requester_email=scenario["requester"],
        source=RequestSource.form,
        now=EVAL_NOW,
        client=client,
    )
    rid = result.request_id

    # 1. The decision matches the grounded label.
    assert result.decision is not None
    assert result.decision.kind is DecisionKind(scenario["expect_decision"])
    if scenario.get("expect_reason"):
        codes = {r.code for r in result.decision.reasons}
        assert scenario["expect_reason"] in codes, f"{rid}: reasons were {codes}"

    # 2. State right after intake, and the zero-writes invariant.
    after = scenario["after_submit"]
    assert result.status.value == after["status"]
    assert _seats_moved(session, rid) == after["seats_moved"]
    _assert_token_backed(session, rid)

    # 3. Optional manager step, then the final state.
    manager = scenario.get("manager")
    if manager:
        if manager["action"] == "approve":
            approve_request(session, request_id=rid, approved_by=manager["by"], now=EVAL_NOW)
        else:
            reject_request(session, request_id=rid, rejected_by=manager["by"], now=EVAL_NOW)
        session.expire_all()  # re-read committed state
        final = scenario["after_manager"]
        request = session.get(Request, rid)
        assert request is not None
        assert request.status.value == final["status"]
        assert _seats_moved(session, rid) == final["seats_moved"]
        _assert_token_backed(session, rid)


def test_scenario_file_is_complete() -> None:
    """Guard the checkpoint size and that ids are unique."""
    ids = [s["id"] for s in _SCENARIOS]
    assert len(ids) == len(set(ids)), "duplicate scenario ids"
    assert len(_SCENARIOS) >= 20, f"expected >= 20 scenarios, found {len(_SCENARIOS)}"
    # The guardrail must be exercised: some needs_approval and some reject cases move zero seats.
    parked = [s for s in _SCENARIOS if s["expect_decision"] in ("needs_approval", "reject")]
    assert all(s["after_submit"]["seats_moved"] == 0 for s in parked)
