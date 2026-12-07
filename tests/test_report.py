"""Spec for the metrics report: operational stats from the DB + the latest intake eval."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.seed import generate
from ticketdesk.metrics.report import _percentile, collect, format_report


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "metrics.db"
    create_schema(path)
    factory = session_factory(path)
    with factory() as s:
        generate(s)
    with factory() as s:
        yield s


def test_percentile_nearest_rank() -> None:
    assert _percentile([], 50) is None
    assert _percentile([10], 95) == 10
    assert _percentile([1, 2, 3, 4], 50) == 2
    assert _percentile([1, 2, 3, 4], 100) == 4


def test_operational_metrics_from_seed(session: Session, tmp_path: Path) -> None:
    m = collect(session, results_dir=tmp_path / "noresults")
    # Seed activity: 4 requests (2 pending, 1 allocated, 1 closed), 2 orders (1 auto, 1 manager).
    assert m.requests_total == 4
    assert m.auto_approved == 1
    assert m.manager_approved == 1
    assert m.auto_approve_rate == 0.5
    assert m.human_in_loop_rate == 0.5
    assert m.rejected == 0
    assert m.requests_with_model == 0  # seed makes no model calls
    assert m.cost_per_request_usd is None
    assert m.eval is None  # empty results dir


def test_eval_section_read_from_results(session: Session, tmp_path: Path) -> None:
    results = tmp_path / "results"
    results.mkdir()
    (results / "intake_1.json").write_text(json.dumps({
        "n_cases": 17, "field_accuracy": 1.0, "tier_accuracy": 1.0,
        "blocking_recall": 1.0, "false_flag_rate": 1.0, "model": "claude-haiku-5-5",
        "cost_usd": 0.0034,
    }))

    m = collect(session, results_dir=results)
    assert m.eval is not None
    assert m.eval["field_accuracy"] == 1.0
    assert m.eval["_source_file"] == "intake_1.json"

    report = format_report(m)
    assert "field accuracy         100%" in report
    assert "seat-tier accuracy     100%" in report
    assert "auto-approve rate      50%" in report


def test_latest_eval_wins(session: Session, tmp_path: Path) -> None:
    import os
    import time

    results = tmp_path / "results"
    results.mkdir()
    old = results / "intake_1.json"
    new = results / "intake_2.json"
    old.write_text(json.dumps({"n_cases": 10, "field_accuracy": 0.9, "model": "x"}))
    new.write_text(json.dumps({"n_cases": 17, "field_accuracy": 1.0, "model": "y"}))
    # Make `new` the more recently modified file regardless of write order.
    now = time.time()
    os.utime(old, (now - 100, now - 100))
    os.utime(new, (now, now))

    m = collect(session, results_dir=results)
    assert m.eval is not None
    assert m.eval["_source_file"] == "intake_2.json"
    assert m.eval["n_cases"] == 17
