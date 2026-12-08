"""Runnable demo for log_redactor: clean up lines from a real-looking log.

    python example.py
"""

from log_redactor import Redactor, Rule, Strategy, redact, scan

LINES = [
    "2026-12-08T15:39:49Z INFO  api  GET /v1/orders?api_key=sk_live_51H8xabcdefghijklmnop 200 12ms",
    "2026-12-08T15:39:50Z ERROR auth login failed for priya.nair@example.com from 203.0.113.7",
    "2026-12-08T15:39:51Z WARN  db   connect postgres://app:s3cretpw@db.internal:5432/orders failed",
    "2026-12-08T15:39:52Z INFO  pay  charge declined for card 4111 1111 1111 1111",
    "2026-12-08T15:39:53Z INFO  sms  sent OTP to +91 98765 43210",
    '2026-12-08T15:39:54Z DEBUG cfg  {"password": "hunter2", "retries": 3}',
    "2026-12-08T15:39:55Z INFO  cron nightly job finished in 4.2s",
]


def show(title):
    print(f"\n{title}\n{'-' * len(title)}")


def main():
    show("Default rules, line by line")
    for line in LINES:
        print("  in :", line)
        print("  out:", redact(line))

    show("What fired (no values leave the audit trail)")
    for finding in scan(LINES[1]):
        print(f"  {finding}")

    show("Same line, three strategies")
    line = "card 4111 1111 1111 1111"
    for strategy in (Strategy.PARTIAL, Strategy.MASK, Strategy.HASH, Strategy.DROP):
        redactor = Redactor([Rule("card", r"\d(?:[ -]?\d){12,18}", strategy)])
        print(f"  {strategy.value:<8} {redactor.redact(line)!r}")

    show("A salted hash keeps the same customer linkable without naming them")
    rule = Rule("customer", r"CUST-\d{5}", Strategy.HASH)
    plain = Redactor([rule]).redact("CUST-10001 and CUST-10001")
    salted = Redactor([rule], salt="deploy-secret").redact("CUST-10001 and CUST-10001")
    print(f"  unsalted {plain}")
    print(f"  salted   {salted}")

    show("Project-specific rules on top of the defaults")
    redactor = Redactor().with_rules(
        Rule("order-id", r"\bORD-\d{6}\b", Strategy.HASH),
        Rule("aadhaar-like", r"\b\d{4} \d{4} \d{4}\b", Strategy.PARTIAL, keep=0),
    )
    print("  ", redactor.redact("ORD-882731 raised for 1234 5678 9012"))

    show("Redacting twice changes nothing")
    once = redact(LINES[2])
    print("  once :", once)
    print("  twice:", redact(once))
    print("  same :", redact(once) == once)

    show("Plain prose is untouched")
    print("  ", redact("release 1.2.3 shipped after 4.2s with 42 passing checks"))


if __name__ == "__main__":
    main()
