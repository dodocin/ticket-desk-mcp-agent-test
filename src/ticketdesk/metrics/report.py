"""The metrics CLI (``make metrics``): the measured story of the system, from the data it logs.

Two sources, kept clearly separate:

- **Operational** — computed from this database's ``runs`` / ``orders`` / ``requests`` tables:
  requests processed, auto-approve rate, human-in-the-loop rate, model cost per request, and intake
  latency (p50/p95). These reflect whatever traffic the DB has seen (the seed's sample activity, or
  real ``/intake`` calls you've made).
- **Intake eval** — the latest ``evals/results/intake_*.json``: extraction field accuracy, seat-tier
  accuracy, blocking-ambiguity recall, the model's false-flag rate, and cost/run on the golden set.
  These are the honest, reproducible accuracy numbers (``make eval``).

Only measured values appear here; a section prints "no data yet" rather than a zero that misleads.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ticketdesk.db.database import db_path, session_factory
from ticketdesk.db.models import ApprovalKind, Order, Request, RequestStatus, Run, RunStep

DEFAULT_RESULTS_DIR = Path("evals/results")


@dataclass(frozen=True)
class Metrics:
    requests_total: int
    requests_by_status: dict[str, int]
    auto_approved: int
    manager_approved: int
    rejected: int
    auto_approve_rate: float | None  # auto / (auto + manager) — among allocated requests
    human_in_loop_rate: float | None  # manager / (auto + manager)
    model_cost_usd: float
    requests_with_model: int
    cost_per_request_usd: float | None
    intake_p50_ms: int | None
    intake_p95_ms: int | None
    eval: dict[str, Any] | None = field(default=None)


def _percentile(values: list[int], pct: float) -> int | None:
    """Nearest-rank percentile (no numpy). ``pct`` in [0, 100]."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(0, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[rank]


def _latest_eval(results_dir: Path) -> dict[str, Any] | None:
    files = sorted(results_dir.glob("intake_*.json"))
    if not files:
        return None
    latest = max(files, key=lambda p: p.stat().st_mtime)
    data: dict[str, Any] = json.loads(latest.read_text())
    data["_source_file"] = latest.name
    return data


def collect(session: Session, *, results_dir: Path = DEFAULT_RESULTS_DIR) -> Metrics:
    by_status: dict[str, int] = {s.value: 0 for s in RequestStatus}
    for status, n in session.execute(select(Request.status, func.count()).group_by(Request.status)):
        by_status[status.value] = n
    requests_total = sum(by_status.values())

    auto = session.scalar(
        select(func.count()).select_from(Order).where(Order.approval_kind == ApprovalKind.auto)
    ) or 0
    manager = session.scalar(
        select(func.count()).select_from(Order).where(Order.approval_kind == ApprovalKind.manager)
    ) or 0
    decided = auto + manager

    model_cost = session.scalar(select(func.coalesce(func.sum(Run.cost_usd), 0.0))) or 0.0
    requests_with_model = session.scalar(
        select(func.count(func.distinct(Run.request_id))).where(
            Run.step == RunStep.intake_extract
        )
    ) or 0
    intake_latencies: list[int] = [
        ms
        for (ms,) in session.execute(
            select(Run.latency_ms).where(
                Run.step == RunStep.intake_extract, Run.latency_ms.is_not(None)
            )
        )
        if ms is not None
    ]

    return Metrics(
        requests_total=requests_total,
        requests_by_status={k: v for k, v in by_status.items() if v},
        auto_approved=auto,
        manager_approved=manager,
        rejected=by_status.get(RequestStatus.rejected.value, 0),
        auto_approve_rate=(auto / decided) if decided else None,
        human_in_loop_rate=(manager / decided) if decided else None,
        model_cost_usd=round(model_cost, 6),
        requests_with_model=requests_with_model,
        cost_per_request_usd=(
            round(model_cost / requests_with_model, 6) if requests_with_model else None
        ),
        intake_p50_ms=_percentile(intake_latencies, 50),
        intake_p95_ms=_percentile(intake_latencies, 95),
        eval=_latest_eval(results_dir),
    )


def _pct(x: float | None) -> str:
    return f"{x * 100:.0f}%" if x is not None else "—"


def format_report(m: Metrics) -> str:
    lines = ["Ticket Desk Agent — metrics", "=" * 32, "", "Operational (this database):"]
    lines.append(f"  requests processed     {m.requests_total}")
    if m.requests_by_status:
        parts = ", ".join(f"{k}={v}" for k, v in sorted(m.requests_by_status.items()))
        lines.append(f"    by status            {parts}")
    lines.append(f"  allocated orders       {m.auto_approved + m.manager_approved} "
                 f"(auto={m.auto_approved}, manager={m.manager_approved})")
    lines.append(f"  auto-approve rate      {_pct(m.auto_approve_rate)}")
    lines.append(f"  human-in-the-loop rate {_pct(m.human_in_loop_rate)}")
    lines.append(f"  rejected               {m.rejected}")
    if m.requests_with_model:
        cost = f"${m.cost_per_request_usd:.4f}" if m.cost_per_request_usd is not None else "—"
        lines.append(f"  model cost / request   {cost} "
                     f"(${m.model_cost_usd:.4f} over {m.requests_with_model} requests)")
        lines.append(f"  intake latency         p50 {m.intake_p50_ms}ms · p95 {m.intake_p95_ms}ms")
    else:
        lines.append("  model cost / latency   no model runs recorded yet")

    lines += ["", "Intake eval (latest golden-set run):"]
    if m.eval is None:
        lines.append("  no eval results yet — run `make eval`")
    else:
        e = m.eval
        lines.append(f"  cases                  {e.get('n_cases')}  ({e.get('model')})")
        lines.append(f"  field accuracy         {_pct(e.get('field_accuracy'))}")
        if "tier_accuracy" in e:
            lines.append(f"  seat-tier accuracy     {_pct(e.get('tier_accuracy'))}")
        recall = e.get("blocking_recall", e.get("ambiguity_recall"))
        lines.append(f"  blocking recall        {_pct(recall)}")
        if "false_flag_rate" in e:
            lines.append(f"  false-flag rate        {_pct(e.get('false_flag_rate'))} (diagnostic)")
        n = max(int(e.get("n_cases", 1)), 1)
        total = float(e.get("cost_usd", 0.0))
        lines.append(f"  cost / run             ${total / n:.4f} (${total:.4f} over {n} cases)")
        lines.append(f"  source                 {e.get('_source_file')}")
    return "\n".join(lines)


def main() -> None:
    import sys

    with session_factory(db_path())() as session:
        metrics = collect(session)
    if "--json" in sys.argv:
        from dataclasses import asdict

        print(json.dumps(asdict(metrics), indent=2))
    else:
        print(format_report(metrics))


if __name__ == "__main__":
    main()
