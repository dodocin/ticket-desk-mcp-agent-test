"""Run logging: record each MCP tool call to the ``runs`` table (telemetry).

Reads log here with ``step=mcp_query``; writes/state changes also go to ``audit_log`` (M3). Logging
is best-effort — if writing the run fails, the tool's own result must not be affected.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session

from ticketdesk.db.database import db_path, session_factory
from ticketdesk.db.models import Run, RunOutcome, RunStep
from ticketdesk.ids import new_id


def record_run(
    session: Session,
    *,
    request_id: str | None,
    step: RunStep,
    outcome: RunOutcome,
    model: str | None = None,
    prompt_version: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cost_usd: float | None = None,
    latency_ms: int | None = None,
    error: str | None = None,
    human_fixed: bool = False,
) -> None:
    """Insert one runs row on the caller's session (caller commits). Used by the intake pipeline."""
    session.add(
        Run(
            id=new_id("run"),
            request_id=request_id,
            step=step,
            model=model,
            prompt_version=prompt_version,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            outcome=outcome,
            error=error,
            human_fixed=human_fixed,
        )
    )


@contextmanager
def mcp_run(tool: str) -> Iterator[None]:
    """Time the wrapped MCP call and record a ``runs`` row (ok or error) when it finishes."""
    start = time.perf_counter()
    outcome = RunOutcome.ok
    error: str | None = None
    try:
        yield
    except Exception as exc:
        outcome = RunOutcome.error
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        latency_ms = int((time.perf_counter() - start) * 1000)
        _record(tool, outcome, latency_ms, error)


def _record(tool: str, outcome: RunOutcome, latency_ms: int, error: str | None) -> None:
    try:
        with session_factory(db_path())() as session:
            session.add(
                Run(
                    id=new_id("run"),
                    request_id=None,
                    step=RunStep.mcp_query,
                    model=None,
                    prompt_version=None,
                    outcome=outcome,
                    latency_ms=latency_ms,
                    error=error if error is None else f"{tool}: {error}",
                )
            )
            session.commit()
    except Exception:
        # Telemetry must never break the tool. Swallow logging failures.
        pass
