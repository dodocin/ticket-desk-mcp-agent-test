"""`make eval` -> run the intake eval set against the real model and score it.

Costs money (real model calls) — run on demand. Seeds a dedicated eval DB with a PINNED base date
so expected ids are reproducible, runs each request through the intake pipeline, and scores:

- field accuracy: exact match on quantity, resolved_account_id, resolved_event_id (the core fields);
- ambiguity recall: of the cases that ARE under-specified, how many the system flagged.

Results print as a table and are written to evals/results/intake_<timestamp>.json.
The MCP-question eval (running Claude *with* the tools) is a separate harness, added later.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from ticketdesk.config import load_config
from ticketdesk.db.database import create_schema, drop_db, session_factory
from ticketdesk.db.models import RequestSource, Run
from ticketdesk.db.seed import generate
from ticketdesk.intake.schema import TicketRequest
from ticketdesk.intake.service import run_intake

EVAL_SEED_DATE = "2026-12-01"
EVAL_NOW = datetime(2026, 12, 1, tzinfo=UTC)
CORE_FIELDS = ("quantity", "account_id", "event_id")
CASES_PATH = Path("evals/requests.jsonl")
RESULTS_DIR = Path("evals/results")


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    text: str
    requester_email: str
    source: str
    expected: dict[str, Any]


def load_cases(path: Path = CASES_PATH) -> list[Case]:
    cases: list[Case] = []
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            cases.append(Case(**row))
    return cases


def score_case(expected: dict[str, Any], ticket: TicketRequest | None) -> dict[str, bool]:
    """Per-field correctness for one case. A failed intake (no ticket) scores all fields wrong."""
    if ticket is None:
        return {f: False for f in CORE_FIELDS} | {"flagged": False}
    got = {
        "quantity": ticket.quantity,
        "account_id": ticket.resolved_account_id,
        "event_id": ticket.resolved_event_id,
    }
    result = {f: got[f] == expected.get(f) for f in CORE_FIELDS}
    result["flagged"] = len(ticket.ambiguities) > 0
    return result


def aggregate(cases: list[Case], scores: list[dict[str, bool]]) -> dict[str, Any]:
    core_total = len(cases) * len(CORE_FIELDS)
    core_correct = sum(score[f] for score in scores for f in CORE_FIELDS)
    expected_ambiguous = [c for c in cases if c.expected.get("ambiguous")]
    flagged_ambiguous = sum(
        1
        for c, s in zip(cases, scores, strict=True)
        if c.expected.get("ambiguous") and s["flagged"]
    )
    return {
        "n_cases": len(cases),
        "field_accuracy": round(core_correct / core_total, 4) if core_total else 0.0,
        "fields_correct": core_correct,
        "fields_total": core_total,
        "ambiguity_recall": (
            round(flagged_ambiguous / len(expected_ambiguous), 4) if expected_ambiguous else None
        ),
    }


def _run_cases(
    cases: list[Case], *, client: object | None
) -> list[tuple[Case, TicketRequest | None]]:
    os.environ["SEED_BASE_DATE"] = EVAL_SEED_DATE
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    db_file = RESULTS_DIR / "eval.db"
    drop_db(db_file)
    create_schema(db_file)
    factory = session_factory(db_file)
    with factory() as session:
        generate(session)

    outcomes: list[tuple[Case, TicketRequest | None]] = []
    for case in cases:
        with factory() as session:
            result = run_intake(
                session,
                raw_text=case.text,
                requester_email=case.requester_email,
                source=RequestSource(case.source),
                client=client,
                now=EVAL_NOW,
            )
            outcomes.append((case, result.ticket))
    return outcomes


def _total_cost(db_file: Path) -> float:
    with session_factory(db_file)() as session:
        total = session.scalar(select(func.coalesce(func.sum(Run.cost_usd), 0.0)))
    return float(total or 0.0)


def run(cases: list[Case] | None = None, *, client: object | None = None) -> dict[str, Any]:
    """Run the eval and return the report dict (also writes it to evals/results/)."""
    cases = cases if cases is not None else load_cases()
    outcomes = _run_cases(cases, client=client)
    scores = [score_case(c.expected, ticket) for c, ticket in outcomes]
    summary = aggregate(cases, scores)
    summary["model"] = load_config().cheap_model
    summary["cost_usd"] = round(_total_cost(RESULTS_DIR / "eval.db"), 6)
    summary["timestamp"] = datetime.now(UTC).isoformat()
    summary["per_case"] = [
        {
            "id": c.id,
            "category": c.category,
            **{f: s[f] for f in CORE_FIELDS},
            "flagged": s["flagged"],
        }
        for (c, _), s in zip(outcomes, scores, strict=True)
    ]
    out_path = RESULTS_DIR / f"intake_{int(time.time())}.json"
    out_path.write_text(json.dumps(summary, indent=2))
    summary["results_file"] = str(out_path)
    return summary


def main() -> None:
    summary = run()
    print(f"Intake eval — {summary['n_cases']} cases — model {summary['model']}")
    print(f"{'id':5} {'category':18} {'qty':4} {'acct':5} {'evt':4} {'flag':4}")
    for row in summary["per_case"]:
        mark = {True: "✓", False: "✗"}
        print(
            f"{row['id']:5} {row['category']:18} "
            f"{mark[row['quantity']]:4} {mark[row['account_id']]:5} "
            f"{mark[row['event_id']]:4} {'A' if row['flagged'] else '-':4}"
        )
    print(
        f"\nfield accuracy: {summary['field_accuracy']:.1%} "
        f"({summary['fields_correct']}/{summary['fields_total']})  "
        f"ambiguity recall: {summary['ambiguity_recall']}  "
        f"cost: ${summary['cost_usd']:.4f}"
    )
    print(f"written: {summary['results_file']}")


if __name__ == "__main__":
    main()
