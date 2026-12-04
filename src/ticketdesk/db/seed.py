"""`make seed` -> build and populate the synthetic DB.

Creates the schema now; the fixed-seed synthetic data generator is the next M1 step.
"""

from __future__ import annotations

from ticketdesk.db.database import create_schema, db_path


def main() -> None:
    path = db_path()
    create_schema(path)
    print(f"schema created at {path} — synthetic seed data generator is the next M1 step")


if __name__ == "__main__":
    main()
