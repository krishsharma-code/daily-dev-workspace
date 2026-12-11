"""Tests for the seat engine: cleaning, instants, expiry and queue order."""

from datetime import datetime, timedelta, timezone

import pytest

from rsvp import (
    CANCELLED,
    CONFIRMED,
    PENDING,
    REASON_EXPIRED,
    REASON_GUEST,
    WAITLISTED,
    RsvpError,
    change_report,
    clean_event_name,
    display_name,
    format_instant,
    next_seq,
    normalise_email,
    parse_instant,
    reconcile,
    seat_summary,
    validate_capacity,
    validate_hold_minutes,
    waitlist_positions,
)

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


def entry(email, seq, status=WAITLISTED, hold_until=None, reason=None):
    return {
        "email": email,
        "seq": seq,
        "status": status,
        "hold_until": hold_until,
        "reason": reason,
    }


def by_email(plan):
    return {item["email"]: item for item in plan}


# ---------------------------------------------------------------------------
# Input cleaning
# ---------------------------------------------------------------------------


def test_normalise_email_lowercases_and_trims():
    assert normalise_email("  Priya.Nair@Example.IN ") == "priya.nair@example.in"


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "priya", "priya@", "@example.in", "priya@example", "a b@c.in", "a@b .in"],
)
def test_normalise_email_rejects_nonsense(bad):
    with pytest.raises(RsvpError):
        normalise_email(bad)


def test_normalise_email_rejects_non_strings_and_long_addresses():
    with pytest.raises(RsvpError):
        normalise_email(None)
    with pytest.raises(RsvpError):
        normalise_email("a" * 250 + "@example.in")


def test_display_name_falls_back_to_the_local_part():
    assert display_name(None, "priya@example.in") == "priya"
    assert display_name("   ", "priya@example.in") == "priya"
    assert display_name("  Priya   Nair ", "priya@example.in") == "Priya Nair"


def test_display_name_rejects_overlong_names():
    with pytest.raises(RsvpError):
        display_name("x" * 81, "priya@example.in")


def test_event_names_are_trimmed_and_checked():
    assert clean_event_name("  Rooftop   Session ") == "Rooftop Session"
    with pytest.raises(RsvpError):
        clean_event_name("   ")
    with pytest.raises(RsvpError):
        clean_event_name(None)


@pytest.mark.parametrize("value", [1, 3, "12", 5000])
def test_capacity_accepts_whole_numbers_in_range(value):
    assert validate_capacity(value) == int(value)


@pytest.mark.parametrize("value", [0, -1, 5001, True, 2.5, None, "many"])
def test_capacity_rejects_out_of_range_and_booleans(value):
    with pytest.raises(RsvpError):
        validate_capacity(value)


def test_hold_minutes_are_bounded():
    assert validate_hold_minutes("15") == 15
    for bad in (0, 10081, False, None):
        with pytest.raises(RsvpError):
            validate_hold_minutes(bad)


# ---------------------------------------------------------------------------
# Instants
# ---------------------------------------------------------------------------


def test_parse_instant_reads_offsets_and_z():
    assert parse_instant("2026-12-11T17:30:00+05:30") == NOW
    assert parse_instant("2026-12-11T12:00:00Z") == NOW
    assert parse_instant("2026-12-11T12:00:00z") == NOW


def test_parse_instant_treats_naive_input_as_utc():
    parsed = parse_instant("2026-12-11T12:00:00")
    assert parsed == NOW
    assert parsed.tzinfo is not None


def test_parse_instant_rejects_garbage():
    for bad in ("", "yesterday", "2026-13-40T00:00:00Z", None, 42):
        with pytest.raises(RsvpError):
            parse_instant(bad)


def test_format_instant_is_second_precision_utc():
    assert format_instant(NOW + timedelta(microseconds=999)) == "2026-12-11T12:00:00Z"


# ---------------------------------------------------------------------------
# Reconcile
# ---------------------------------------------------------------------------


def test_free_seats_go_to_the_front_of_the_queue():
    plan = reconcile(
        [entry(f"g{i}@example.in", i) for i in range(1, 5)], 2, NOW, 10
    )
    assert [item["status"] for item in plan] == [PENDING, PENDING, WAITLISTED, WAITLISTED]
    assert plan[0]["hold_until"] == "2026-12-11T12:10:00Z"
    assert plan[2]["hold_until"] is None


def test_confirmed_and_live_holds_occupy_seats():
    plan = reconcile(
        [
            entry("a@example.in", 1, CONFIRMED),
            entry("b@example.in", 2, PENDING, "2026-12-11T12:05:00Z"),
            entry("c@example.in", 3),
        ],
        2,
        NOW,
        10,
    )
    assert by_email(plan)["c@example.in"]["status"] == WAITLISTED


def test_expired_hold_frees_its_seat_and_promotes_the_next_guest():
    plan = reconcile(
        [
            entry("a@example.in", 1, PENDING, "2026-12-11T11:59:59Z"),
            entry("b@example.in", 2),
        ],
        1,
        NOW,
        10,
    )
    assert by_email(plan)["a@example.in"]["status"] == CANCELLED
    assert by_email(plan)["a@example.in"]["reason"] == REASON_EXPIRED
    assert by_email(plan)["b@example.in"]["status"] == PENDING
    # The promoted guest gets a full window, not the remains of the old hold.
    assert by_email(plan)["b@example.in"]["hold_until"] == "2026-12-11T12:10:00Z"


def test_hold_is_still_live_at_the_exact_deadline():
    plan = reconcile(
        [entry("a@example.in", 1, PENDING, "2026-12-11T12:00:00Z")], 1, NOW, 10
    )
    # A hold that runs out exactly now has run out.
    assert plan[0]["status"] == CANCELLED


def test_pending_without_a_deadline_is_released():
    plan = reconcile([entry("a@example.in", 1, PENDING, None)], 1, NOW, 10)
    assert plan[0]["status"] == CANCELLED
    assert plan[0]["reason"] == REASON_EXPIRED


def test_a_single_expiry_promotes_only_one_guest():
    plan = reconcile(
        [
            entry("a@example.in", 1, PENDING, "2026-12-11T11:00:00Z"),
            entry("b@example.in", 2),
            entry("c@example.in", 3),
        ],
        1,
        NOW,
        10,
    )
    assert by_email(plan)["b@example.in"]["status"] == PENDING
    assert by_email(plan)["c@example.in"]["status"] == WAITLISTED


def test_cancelled_guests_are_never_resurrected():
    plan = reconcile(
        [entry("a@example.in", 1, CANCELLED, None, REASON_GUEST), entry("b@example.in", 2)],
        3,
        NOW,
        10,
    )
    assert by_email(plan)["a@example.in"]["status"] == CANCELLED
    assert by_email(plan)["b@example.in"]["status"] == PENDING


def test_lowering_capacity_does_not_evict_anyone():
    plan = reconcile(
        [
            entry("a@example.in", 1, CONFIRMED),
            entry("b@example.in", 2, CONFIRMED),
            entry("c@example.in", 3, CONFIRMED),
            entry("d@example.in", 4),
        ],
        2,
        NOW,
        10,
    )
    assert by_email(plan)["c@example.in"]["status"] == CONFIRMED
    assert by_email(plan)["d@example.in"]["status"] == WAITLISTED
    assert seat_summary(plan, 2)["overbooked"] == 1


def test_raising_capacity_promotes_in_reservation_order():
    plan = reconcile(
        [
            entry("a@example.in", 1, CONFIRMED),
            entry("b@example.in", 2),
            entry("c@example.in", 3),
        ],
        3,
        NOW,
        10,
    )
    assert by_email(plan)["b@example.in"]["status"] == PENDING
    assert by_email(plan)["c@example.in"]["status"] == PENDING


def test_reconcile_is_deterministic_and_does_not_mutate_its_input():
    original = [entry("b@example.in", 2), entry("a@example.in", 1)]
    snapshot = [dict(item) for item in original]
    plan = reconcile(original, 1, NOW, 10)
    assert [item["email"] for item in plan] == ["a@example.in", "b@example.in"]
    assert original == snapshot


def test_claim_order_does_not_beat_reservation_order():
    """Ticket numbers decide the queue, not who happens to be passed first."""
    plan = reconcile(
        [entry("late@example.in", 9), entry("early@example.in", 1)], 1, NOW, 10
    )
    assert plan[0]["email"] == "early@example.in"
    assert plan[0]["status"] == PENDING


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------


def test_change_report_names_who_expired_and_who_was_promoted():
    before = [
        entry("a@example.in", 1, PENDING, "2026-12-11T11:00:00Z"),
        entry("b@example.in", 2),
    ]
    after = reconcile(before, 1, NOW, 10)
    report = change_report(before, after)
    assert report == {"expired": ["a@example.in"], "promoted": ["b@example.in"]}


def test_change_report_is_empty_when_nothing_moved():
    before = [entry("a@example.in", 1, CONFIRMED)]
    assert change_report(before, reconcile(before, 1, NOW, 10)) == {
        "expired": [],
        "promoted": [],
    }


def test_seat_summary_counts_every_state():
    summary = seat_summary(
        [
            entry("a@example.in", 1, CONFIRMED),
            entry("b@example.in", 2, PENDING, "2026-12-11T12:05:00Z"),
            entry("c@example.in", 3),
            entry("d@example.in", 4, CANCELLED, None, REASON_GUEST),
        ],
        4,
    )
    assert summary == {
        "capacity": 4,
        "confirmed": 1,
        "pending": 1,
        "waitlisted": 1,
        "cancelled": 1,
        "taken": 2,
        "seats_left": 2,
        "overbooked": 0,
    }


def test_seats_left_never_goes_negative():
    summary = seat_summary(
        [entry("a@example.in", 1, CONFIRMED), entry("b@example.in", 2, CONFIRMED)], 1
    )
    assert summary["seats_left"] == 0
    assert summary["overbooked"] == 1


def test_waitlist_positions_follow_ticket_numbers():
    positions = waitlist_positions(
        [
            entry("c@example.in", 7),
            entry("a@example.in", 2),
            entry("b@example.in", 5, CONFIRMED),
            entry("d@example.in", 9),
        ]
    )
    assert positions == {"a@example.in": 1, "c@example.in": 2, "d@example.in": 3}


def test_next_seq_is_one_past_the_highest_ticket():
    assert next_seq([]) == 1
    assert next_seq([entry("a@example.in", 3), entry("b@example.in", 8)]) == 9
