"""Runnable demo: build a one-week rota for a small support team.

    python server/example.py
"""

from __future__ import annotations

from rota import build_roster

TEAM = [
    {"id": "asha", "name": "Asha", "max_shifts": 3, "unavailable": ["2026-12-09"]},
    {"id": "bharat", "name": "Bharat", "unavailable": ["2026-12-11", "2026-12-12"]},
    {"id": "chitra", "name": "Chitra", "max_shifts": 3},
    {"id": "dev", "name": "Dev"},
]


def main() -> None:
    roster = build_roster(
        TEAM,
        "2026-12-07",
        "2026-12-13",
        slots_per_day=1,
        weekdays="mon,tue,wed,thu,fri,sat,sun",
    )

    print(f"Rota {roster['start']} -> {roster['end']} "
          f"({roster['slots_per_day']} slot/day, {', '.join(roster['weekdays'])})\n")

    for day in roster["days"]:
        cells = []
        for slot in day["slots"]:
            cells.append(slot["person"] or f"— ({slot['reason']})")
        print(f"  {day['day']}  {day['weekday']}  {', '.join(cells)}")

    report = roster["report"]
    print(f"\n{report['filled']}/{report['total_slots']} slots filled, "
          f"spread {report['spread']} shift(s)")

    width = max(len(entry["name"]) for entry in report["per_person"])
    for entry in report["per_person"]:
        cap = "no cap" if entry["max_shifts"] is None else f"cap {entry['max_shifts']}"
        bar = "█" * entry["shifts"]
        print(f"  {entry['name']:<{width}}  {bar:<5} {entry['shifts']}  "
              f"({entry['share']:>4}%, {cap})")

    for warning in report["warnings"]:
        print(f"  ! {warning}")


if __name__ == "__main__":
    main()
