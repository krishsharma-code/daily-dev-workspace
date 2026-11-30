"""Runnable demo: an order lifecycle with a refund guard and a wildcard cancel.

Run it with:

    cd python/state-machine
    python example.py
"""

from state_machine import StateMachine, StateMachineError, Transition, TransitionError

REFUND_WINDOW_DAYS = 7


def refundable(record):
    """A guard: only a paid order inside the refund window can be refunded."""
    return record.get("days_since_payment", 10**6) <= REFUND_WINDOW_DAYS


def cancellable(record):
    """A guard on the wildcard edge: an order already finished cannot be cancelled."""
    return record.source not in ("cancelled", "refunded")


def log(record):
    print(
        f"    [audit] #{record.index} {record.source} --{record.event}--> "
        f"{record.target}  payload={dict(record.payload)}"
    )


def build_order_machine():
    return StateMachine(
        name="order",
        initial="draft",
        transitions=[
            ("draft", "submit", "awaiting_payment"),
            ("awaiting_payment", "pay", "paid"),
            Transition("awaiting_payment", "expire", "cancelled"),
            Transition("paid", "ship", "shipped", action=log),
            Transition("shipped", "deliver", "delivered", action=log),
            Transition("delivered", "refund", "refunded", guard=refundable, action=log),
            Transition("paid", "refund", "refunded", guard=refundable, action=log),
            # A wildcard edge: cancelling is allowed from anywhere that has no
            # more specific handler for the same event.
            Transition("*", "cancel", "cancelled", guard=cancellable, action=log),
        ],
        on_enter={
            "cancelled": lambda record: print(f"    [hook] order cancelled after {record.source}"),
        },
    )


def main():
    print("1. A happy path")
    sm = build_order_machine()
    for event, payload in [
        ("submit", {}),
        ("pay", {"amount": 2499}),
        ("ship", {"courier": "Delhivery"}),
        ("deliver", {"days_since_payment": 2}),
    ]:
        sm.fire(event, payload)
    print(f"    state = {sm.current!r}, transitions fired = {len(sm.history)}\n")

    print("2. A guard says no")
    try:
        sm.fire("refund", {"days_since_payment": 30})
    except TransitionError as exc:
        print(f"    refused: {exc}")
    print(f"    still {sm.current!r}\n")

    print("3. A guard says yes")
    sm2 = build_order_machine()
    for event in ("submit", "pay"):
        sm2.fire(event)
    sm2.fire("refund", {"days_since_payment": 3, "reason": "damaged"})
    print(f"    state = {sm2.current!r}\n")

    print("4. An event that does not exist from here")
    try:
        sm2.fire("ship")
    except TransitionError as exc:
        print(f"    refused: {exc}\n")

    print("5. The wildcard cancel edge, and its guard")
    sm3 = build_order_machine()
    sm3.fire("submit")
    sm3.fire("cancel", {"reason": "customer changed their mind"})
    print(f"    state = {sm3.current!r}")
    try:
        sm3.fire("cancel", {"reason": "again"})
    except TransitionError as exc:
        print(f"    refused: {exc}")
    print()

    print("6. What is possible right now?")
    print(f"    allowed_events() = {sm.allowed_events({'days_since_payment': 1})}")
    print(f"    can('refund') = {sm.can('refund', {'days_since_payment': 1})}")
    print(f"    can('refund') = {sm.can('refund', {'days_since_payment': 99})}\n")

    print("7. Machine health")
    print(f"    unreachable_states() = {sm.unreachable_states()}")

    pipeline = StateMachine(
        initial="queued",
        transitions=[("queued", "start", "building"), ("building", "pass", "done"),
                     ("building", "fail", "failed")],
    )
    print(f"    pipeline terminal_states() = {pipeline.terminal_states()}\n")

    print("8. A bad definition is caught when it is built")
    try:
        StateMachine(
            initial="draft",
            transitions=[("draft", "submit", "review"), ("draft", "submit", "published")],
        )
    except StateMachineError as exc:
        print(f"    {type(exc).__name__}: {exc}\n")

    print("9. The diagram, generated from the machine itself")
    print("    " + sm.to_mermaid().replace("\n", "\n    "))


if __name__ == "__main__":
    main()
