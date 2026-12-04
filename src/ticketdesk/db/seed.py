"""`make seed` -> build the schema and populate it with fixed-seed synthetic data.

All data is fictional (company: Suiteside Hospitality). Teams, venues, and client accounts are
invented; staff use the reserved ``@suiteside.example`` domain. A fixed RNG seed makes the data
reproducible; event dates are relative to today so the demo always shows upcoming events.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, db_path, session_factory
from ticketdesk.db.models import (
    Account,
    ComplianceRule,
    Employee,
    Event,
    EventCategory,
    Inventory,
    RuleKind,
    SeatTier,
    Venue,
)

SEED = 42
NUM_EVENTS = 40

VENUES: list[tuple[str, str, str, str]] = [
    ("ven_01", "Harbor Arena", "Los Angeles", "America/Los_Angeles"),
    ("ven_02", "Lakefront Center", "Chicago", "America/Chicago"),
    ("ven_03", "Liberty Garden", "New York", "America/New_York"),
    ("ven_04", "Summit Pavilion", "Denver", "America/Denver"),
    ("ven_05", "Bayfront Hall", "Miami", "America/New_York"),
    ("ven_06", "Cascade Dome", "Seattle", "America/Los_Angeles"),
]

# (tier, section, row, seat_count, face_value_cents) — one block per event; 38 seats/event.
SEAT_BLOCKS: list[tuple[SeatTier, str, str, int, int]] = [
    (SeatTier.courtside, "CS", "1", 4, 150_000),
    (SeatTier.suite, "STE-A", "1", 4, 250_000),
    (SeatTier.suite, "STE-B", "1", 4, 250_000),
    (SeatTier.club, "CL", "A", 8, 60_000),
    (SeatTier.lower_bowl, "LB", "5", 10, 35_000),
    (SeatTier.upper_bowl, "UB", "20", 8, 9_000),
]

NICKNAMES: dict[EventCategory, list[str]] = {
    EventCategory.basketball: ["Condors", "Surge", "Gusts", "Sentinels", "Peaks", "Monarchs"],
    EventCategory.hockey: ["Frost", "Icebreakers", "Glaciers", "Voyageurs", "Current", "Keepers"],
    EventCategory.baseball: ["Sluggers", "Ironbacks", "Dockhands", "Pioneers", "Larks", "Bisons"],
}
CONCERT_ACTS = [
    "The Wandering Lights",
    "Neon Harbor",
    "Velvet Compass",
    "Midnight Arcade",
    "Echo & Ivory",
    "Northbound",
]
OTHER_EVENTS = ["Comedy Night", "Family Ice Show", "Exhibition Match", "Awards Gala"]
AWAY_CITIES = ["Bay City", "Riverton", "Lakeside", "Fairview", "Westport", "Cedar Falls"]

FIRST_NAMES = [
    "Ava", "Liam", "Noah", "Emma", "Olivia", "Ethan", "Mia", "Lucas", "Sophia",
    "Mason", "Isabella", "Logan", "Amelia", "James", "Harper", "Benjamin", "Ella",
    "Henry", "Grace", "Jack", "Chloe", "Daniel", "Lily", "Owen", "Zoe",
]
LAST_NAMES = [
    "Reyes", "Patel", "Nguyen", "Kim", "Okafor", "Santos", "Cohen", "Rivera", "Haddad",
    "Lopez", "Mbeki", "Flores", "Chen", "Rossi", "Dubois", "Silva", "Novak", "Khan",
    "Ortega", "Walsh", "Freeman", "Ibrahim", "Park", "Costa", "Moreno",
]
TEAMS = ["Sales", "Account Management", "Partnerships"]

CORPORATE_ACCOUNTS = [
    "Acme Corp", "Globex", "Initech", "Contoso", "Fabrikam", "Northwind Traders",
    "Adventure Works", "Brightwater Capital", "Summit Logistics", "Ridgeline Pharma",
    "Harborview Health", "Copperline Energy", "Blue Delta Foods", "Ironwood Realty",
    "Lumen Software", "Cascade Freight", "Starpoint Media", "Evergreen Retail",
    "Granite Financial", "Tidewater Shipping", "Firstlight Insurance", "Oakfield Motors",
    "Silverpeak Mining", "Clearwater Beverages", "Monarch Airlines", "Redwood Telecom",
    "Pinnacle Robotics",
]
GOVERNMENT_ACCOUNTS = ["City of Harbor", "State Transit Authority", "Harbor County Schools"]
# Government is intentionally excluded here — it is set explicitly on government accounts.
INDUSTRIES = [
    "Technology", "Finance", "Healthcare", "Logistics", "Energy", "Media",
    "Retail", "Manufacturing", "Insurance", "Telecom",
]

COMPLIANCE_RULES: list[tuple[str, str, RuleKind, dict[str, int]]] = [
    ("rule_01", "Per-guest gift limit", RuleKind.per_guest_gift_limit, {"limit_cents": 50_000}),
    ("rule_02", "Annual per-account limit", RuleKind.annual_account_limit,
     {"limit_cents": 2_000_000}),
    ("rule_03", "Government officials -> manual", RuleKind.government_manual, {}),
    ("rule_04", "Same-day requests -> manual", RuleKind.same_day_manual, {}),
    ("rule_05", "Minimum lead time", RuleKind.min_lead_time_hours, {"hours": 48}),
]


def _employees(rng: random.Random) -> list[Employee]:
    emps: list[Employee] = []
    # One VP at the top.
    emps.append(
        Employee(
            id="emp_001", name="Ava Reyes", email="ava.reyes@suiteside.example",
            team="Executive", manager_id=None, approval_limit=1_000_000,
        )
    )
    # Three directors reporting to the VP, one per team.
    directors: list[str] = []
    for i, team in enumerate(TEAMS, start=2):
        eid = f"emp_{i:03d}"
        directors.append(eid)
        first, last = FIRST_NAMES[i], LAST_NAMES[i]
        emps.append(
            Employee(
                id=eid, name=f"{first} {last}", email=f"{first}.{last}@suiteside.example".lower(),
                team=team, manager_id="emp_001", approval_limit=500_000,
            )
        )
    # Remaining individual contributors reporting to a director.
    for i in range(5, 26):
        eid = f"emp_{i:03d}"
        director = directors[(i - 5) % len(directors)]
        team = TEAMS[(i - 5) % len(TEAMS)]
        first, last = FIRST_NAMES[i % len(FIRST_NAMES)], LAST_NAMES[i % len(LAST_NAMES)]
        emps.append(
            Employee(
                id=eid, name=f"{first} {last}",
                email=f"{first}.{last}{i}@suiteside.example".lower(),
                team=team, manager_id=director, approval_limit=100_000,
            )
        )
    return emps


def _accounts(rng: random.Random, employee_ids: list[str]) -> list[Account]:
    accts: list[Account] = []
    idx = 1
    for name in CORPORATE_ACCOUNTS:
        accts.append(
            Account(
                id=f"acct_{idx:04d}", name=name, industry=rng.choice(INDUSTRIES),
                owner_employee_id=rng.choice(employee_ids), is_government=False,
                annual_gift_total=rng.randrange(0, 1_500_001, 1_000),
            )
        )
        idx += 1
    for name in GOVERNMENT_ACCOUNTS:
        accts.append(
            Account(
                id=f"acct_{idx:04d}", name=name, industry="Government",
                owner_employee_id=rng.choice(employee_ids), is_government=True,
                annual_gift_total=rng.randrange(0, 500_001, 1_000),
            )
        )
        idx += 1
    return accts


def _events_and_inventory(rng: random.Random) -> tuple[list[Event], list[Inventory]]:
    events: list[Event] = []
    inventory: list[Inventory] = []
    base = datetime.now(UTC).date()
    categories = list(EventCategory)
    seat_counter = 1
    for n in range(1, NUM_EVENTS + 1):
        eid = f"evt_{n:04d}"
        venue = rng.choice(VENUES)
        category = rng.choice(categories)
        if category == EventCategory.concert:
            name = rng.choice(CONCERT_ACTS)
        elif category == EventCategory.other:
            name = rng.choice(OTHER_EVENTS)
        else:
            home = rng.choice(NICKNAMES[category])
            away_city = rng.choice(AWAY_CITIES)
            away = rng.choice(NICKNAMES[category])
            name = f"{venue[2]} {home} vs {away_city} {away}"
        day = base + timedelta(days=rng.randint(1, 89))
        hour = rng.choice([18, 19, 20])
        local = datetime(day.year, day.month, day.day, hour, 0, tzinfo=ZoneInfo(venue[3]))
        events.append(
            Event(
                id=eid, venue_id=venue[0], name=name,
                starts_at=local.astimezone(UTC), category=category,
            )
        )
        for tier, section, row, count, face in SEAT_BLOCKS:
            for s in range(1, count + 1):
                inventory.append(
                    Inventory(
                        id=f"seat_{seat_counter:06d}", event_id=eid, section=section,
                        row=row, seat=str(s), tier=tier, face_value=face,
                    )
                )
                seat_counter += 1
    return events, inventory


def generate(session: Session) -> dict[str, int]:
    """Populate an empty schema. Returns row counts for verification."""
    rng = random.Random(SEED)

    employees = _employees(rng)
    session.add_all(employees)
    employee_ids = [e.id for e in employees]

    accounts = _accounts(rng, employee_ids)
    venues = [Venue(id=v[0], name=v[1], city=v[2], timezone=v[3]) for v in VENUES]
    events, inventory = _events_and_inventory(rng)
    rules = [
        ComplianceRule(id=rid, name=name, kind=kind, params_json=params)
        for rid, name, kind, params in COMPLIANCE_RULES
    ]

    session.add_all(venues)
    session.add_all(accounts)
    session.add_all(events)
    session.add_all(inventory)
    session.add_all(rules)
    session.commit()

    return {
        "venues": len(venues),
        "events": len(events),
        "inventory": len(inventory),
        "accounts": len(accounts),
        "government_accounts": sum(1 for a in accounts if a.is_government),
        "employees": len(employees),
        "compliance_rules": len(rules),
    }


def main() -> None:
    path = db_path()
    create_schema(path)
    factory = session_factory(path)
    with factory() as session:
        if session.scalar(select(func.count()).select_from(Venue)):
            print(f"{path} already seeded — run `make reset` to rebuild")
            return
        counts = generate(session)
    print(f"seeded {path}:")
    for k, v in counts.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
