"""A runnable tour of the engine with a frozen clock -- no server, no sockets.

Run it from this folder::

    python server/example.py
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from store import EventStore  # noqa: E402

START = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


def show(store: EventStore, moment: datetime, note: str) -> None:
    view = store.event_view("rooftop-listening-session", now=moment)
    seats = view["seats"]
    print(f"\n{note}  ({moment.strftime('%H:%M')} UTC)")
    print(
        f"  seats: {seats['taken']}/{seats['capacity']} taken,"
        f" {seats['seats_left']} free, {seats['waitlisted']} waiting"
    )
    for entry in view["reservations"]:
        place = (
            f" #{entry['waitlist_position']}" if entry["waitlist_position"] else ""
        )
        hold = f"until {entry['hold_until'][11:16]} " if entry["hold_until"] else ""
        reason = f" ({entry['reason']})" if entry["reason"] else ""
        print(f"    {entry['name']:<16} {entry['status']:<10}{hold}{place} {reason}".rstrip())


def main() -> None:
    with EventStore(":memory:") as store:
        store.create_event(
            "Rooftop Listening Session",
            capacity=3,
            hold_minutes=10,
            starts_at="2026-12-18T19:30:00+05:30",
            now=START,
        )

        guests = [
            ("Priya Nair", "priya@example.in"),
            ("Rahul Verma", "rahul@example.in"),
            ("Sam Fernandes", "sam@example.in"),
            ("Aisha Khan", "aisha@example.in"),
            ("Vikram Rao", "vikram@example.in"),
        ]
        for name, email in guests:
            store.reserve("rooftop-listening-session", email, name, now=START)
        show(store, START, "Five people ask for three seats")

        store.claim("rooftop-listening-session", "priya@example.in", now=START + timedelta(minutes=2))
        store.claim("rooftop-listening-session", "rahul@example.in", now=START + timedelta(minutes=3))
        show(store, START + timedelta(minutes=3), "Priya and Rahul claim their seats")

        # Sam never claims, so the hold runs out and Aisha takes the seat.
        later = START + timedelta(minutes=12)
        report = store.tick("rooftop-listening-session", now=later)
        print(f"\n  holds that ran out: {report['expired']}")
        print(f"  promoted from the waitlist: {report['promoted']}")
        show(store, later, "Sam's hold expires, Aisha is offered the seat")

        store.cancel("rooftop-listening-session", "rahul@example.in", now=later + timedelta(minutes=1))
        show(
            store,
            later + timedelta(minutes=1),
            "Rahul cancels, Vikram moves up",
        )

        store.set_capacity("rooftop-listening-session", 2, now=later + timedelta(minutes=2))
        view = store.event_view("rooftop-listening-session", now=later + timedelta(minutes=2))
        print(f"\n  capacity lowered to 2 -> overbooked by {view['seats']['overbooked']}")


if __name__ == "__main__":
    main()
