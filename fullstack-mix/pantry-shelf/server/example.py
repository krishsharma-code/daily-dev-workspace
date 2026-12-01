"""A runnable tour of the pantry engine and the store -- no sockets involved.

Run from this folder::

    python example.py
"""

from datetime import date

from pantry import expiry_bucket, waste_summary
from store import PantryStore, StockShortfall

TODAY = date(2026, 11, 25)  # a Wednesday


def show(title: str) -> None:
    print()
    print(title)
    print("-" * len(title))


def main() -> None:
    with PantryStore(":memory:") as store:
        show("1. Stock the shelf")
        rice = store.create_item("Basmati Rice", "g")
        milk = store.create_item("Milk", "ml")
        paneer = store.create_item("Paneer", "g")

        store.add_batch(rice["id"], 1000, "2027-03-01", "5 kg bag")
        store.add_batch(rice["id"], 500, None, "decanted into a jar")
        store.add_batch(milk["id"], 500, "2026-11-27")
        store.add_batch(milk["id"], 1000, "2026-12-08")
        store.add_batch(paneer["id"], 200, "2026-11-20")
        for item in (rice, milk, paneer):
            stock = store.stock(item["id"], TODAY)
            print(
                f"  {item['name']:<14} {stock['total']:>5} {item['unit']:<4} "
                f"soon={stock['soon']:<5} expired={stock['expired']}"
            )

        show("2. Drink the milk (oldest expiry first)")
        result = store.consume(milk["id"], 700, today=TODAY, note="breakfast")
        for allocation in result["allocations"]:
            print(
                f"  took {allocation['quantity']:>4} ml from the batch "
                f"expiring {allocation['expires_on']}"
            )
        print(f"  {result['stock']['total']} ml left")

        show("3. Ask for more milk than is there")
        try:
            store.consume(milk["id"], 5000, today=TODAY)
        except StockShortfall as exc:
            print(f"  refused: {exc}")
            print(f"  details: {exc.details}")

        show("4. The paneer went off -- consume is refused, discard is not")
        try:
            store.consume(paneer["id"], 100, today=TODAY)
        except StockShortfall as exc:
            print(f"  refused: {exc}")
        discarded = store.discard(paneer["id"], 200, today=TODAY, note="mouldy")
        print(f"  discarded {discarded['quantity']} g; {discarded['stock']['total']} g left")

        show("5. What is about to go off")
        store.add_batch(milk["id"], 250, "2026-11-28", "small carton")
        store.add_batch(rice["id"], 400, "2026-11-30", "leftover scoop")
        board = store.board(TODAY, warn_days=7)
        for row in board["expiring"]:
            bucket = expiry_bucket(row["expires_on"], TODAY, board["warn_days"])
            print(
                f"  {row['name']:<14} {row['remaining']:>5} {row['unit']:<4} "
                f"expires {row['expires_on']} ({bucket}, {row['days_left']} days)"
            )

        show("6. Waste so far")
        waste = waste_summary(store.all_events(), TODAY, days=30)
        print(f"  consumed {waste['consumed']}, discarded {waste['discarded']}")
        print(f"  waste rate {waste['percent']}% of everything that left the shelf")

        show("7. The ledger")
        for event in store.events(milk["id"]):
            print(
                f"  {event['day']}  {event['kind']:<8} {event['quantity']:>5} ml  "
                f"{event['note']}"
            )


if __name__ == "__main__":
    main()
