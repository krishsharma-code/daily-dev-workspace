"""A worked example of the leave ledger, with no sockets and no browser.

Run it to watch one leave year happen end to end::

    python server/example.py

It prints the accrual, a request that draws the soonest-expiring days first, a
cancellation that puts them back, and a year-end rollover where the carry cap
eats the surplus. :func:`load_example` is also what the API's *Load example*
button calls, so the demo in the browser and the tour in the terminal are the
same data.
"""

from __future__ import annotations

import os
import sys
from datetime import date
from typing import Optional

# Allow running this file directly (``python server/example.py``).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from leave import format_date  # noqa: E402
from store import LeaveStore, StoreError  # noqa: E402

__all__ = ["HOLIDAYS", "TEAM", "load_example", "main"]

#: A small Indian office calendar for 2026.
HOLIDAYS = [
    {"on": "2026-01-01", "name": "New Year's Day"},
    {"on": "2026-01-26", "name": "Republic Day"},
    {"on": "2026-03-04", "name": "Holi"},
    {"on": "2026-05-01", "name": "Maharashtra Day"},
    {"on": "2026-08-15", "name": "Independence Day"},
    {"on": "2026-10-02", "name": "Gandhi Jayanti"},
    {"on": "2026-11-08", "name": "Diwali"},
    {"on": "2026-12-25", "name": "Christmas"},
]

#: Four people with deliberately different policies, so the demo shows the rules.
TEAM = [
    {
        "code": "priya-nair",
        "name": "Priya Nair",
        "joined_on": "2026-01-05",
        "monthly_accrual": 1.5,
        "carry_cap": 12,
        "carry_months": 3,
        "max_negative": 0,
    },
    {
        "code": "rahul-verma",
        "name": "Rahul Verma",
        "joined_on": "2026-08-17",
        "monthly_accrual": 1.5,
        "carry_cap": 12,
        "carry_months": 3,
        "max_negative": 2,
    },
    {
        "code": "sam-fernandes",
        "name": "Sam Fernandes",
        "joined_on": "2026-02-16",
        "monthly_accrual": 1.25,
        "carry_cap": 0,
        "carry_months": 1,
        "max_negative": 0,
    },
    {
        "code": "aisha-khan",
        "name": "Aisha Khan",
        "joined_on": "2026-06-01",
        "monthly_accrual": 2,
        "carry_cap": 30,
        "carry_months": 6,
        "max_negative": 5,
    },
]


def load_example(store: LeaveStore, as_of: Optional[str] = None) -> dict:
    """Create the demo team, their holidays and a couple of requests.

    Safe to press twice: the store refuses a duplicate code and this function
    skips people who already exist, so nothing is credited twice.
    """
    moment = as_of or format_date(date.today())
    store.set_holidays(HOLIDAYS)

    added = []
    for person in TEAM:
        if store.get_employee(person["code"]) is not None:
            continue
        added.append(store.add_employee(**person)["code"])

    for person in TEAM:
        store.accrue(person["code"], moment)

    # Two requests in flight, one of each kind, so the console has something to
    # approve the moment it opens.
    if not store.list_requests():
        store.request("priya-nair", "2026-12-28", "2026-12-31", reason="Year-end break")
        store.request("rahul-verma", "2026-12-21", portion="half", reason="Paperwork")

    return {
        "as_of": moment,
        "added": added,
        "employees": [person["code"] for person in TEAM],
        "holidays": len(HOLIDAYS),
    }


def _print_balance(store: LeaveStore, code: str, as_of: str) -> None:
    view = store.balance(code, as_of)
    person = view["employee"]
    print(
        f"  {person['name']:<16} available {view['available']:>5.2f}  "
        f"pending {view['pending']:>4.2f}  approved {view['approved']:>4.2f}  "
        f"lapsed {view['lapsed']:>4.2f}  free {view['free']:>5.2f}"
    )


def main() -> None:
    store = LeaveStore()
    print("Leave ledger -- worked example (no sockets)\n")

    print("1. Load the demo team and accrue to 2026-12-20")
    load_example(store, "2026-12-20")
    for person in TEAM:
        _print_balance(store, person["code"], "2026-12-20")

    print("\n2. Approve Priya's year-end request -- soonest-expiring days go first")
    request = next(
        item for item in store.list_requests("pending") if item["employee_id"] == 1
    )
    result = store.approve(request["id"], "2026-12-20")
    for entry in result["draws"]:
        print(f"  took {entry['days']:>4.2f} from lot #{entry['lot_id']}"
              f" (expires {entry['expires_on']})")
    _print_balance(store, "priya-nair", "2026-12-20")

    print("\n3. Rahul may go 2 days negative -- 13 days is past even that")
    try:
        store.request("rahul-verma", "2027-01-04", "2027-01-20", reason="Family trip")
    except StoreError as exc:
        print(f"  refused: {exc}")
    booked = store.request("rahul-verma", "2027-01-04", "2027-01-06", reason="Family trip")
    print(f"  accepted: {booked['request']['days']:g} day(s) pending")

    print("\n4. Cancel Priya's approved request -- the days go back to their lots")
    store.cancel(request["id"])
    _print_balance(store, "priya-nair", "2026-12-20")

    print("\n5. Roll 2026 forward: 12 days carry, the rest lapses")
    report = store.rollover("priya-nair", 2026, "2027-01-02")
    print(
        f"  leftover {report['leftover']:g}  carried {report['carried']:g}"
        f"  lapsed {report['lapsed']:g}  expires {report['expires_on']}"
    )
    _print_balance(store, "priya-nair", "2027-02-01")

    print("\n6. On 2027-04-01 the carried days are gone")
    _print_balance(store, "priya-nair", "2027-04-01")
    print("\nDone. Start the app with: python server/app.py")


if __name__ == "__main__":
    main()
