"""`make reset` -> drop the DB and rebuild it to the seeded state."""

from __future__ import annotations

from ticketdesk.db.database import db_path, drop_db
from ticketdesk.db.seed import main as seed_main


def main() -> None:
    path = db_path()
    drop_db(path)
    seed_main()
    print(f"reset db at {path}")


if __name__ == "__main__":
    main()
