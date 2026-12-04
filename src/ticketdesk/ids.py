"""Id generation for rows created at runtime (runs, approvals, audit, orders).

Seeded rows get readable sequential ids from the generator; runtime rows get a prefixed random id.
"""

from __future__ import annotations

import uuid


def new_id(prefix: str) -> str:
    """Return a prefixed, unique id, e.g. ``new_id("run") -> "run_a1b2c3d4e5f6"``."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"
