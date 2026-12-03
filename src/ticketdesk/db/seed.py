"""`make seed` -> build and populate the synthetic DB.

M0: create an empty SQLite file. M1 replaces this with the fixed-seed synthetic data generator.
"""

from __future__ import annotations

from ticketdesk.db.database import create_empty_db, db_path


def main() -> None:
    path = db_path()
    create_empty_db(path)
    print(f"seeded (empty) db at {path} — real synthetic seed data arrives in M1")


if __name__ == "__main__":
    main()
