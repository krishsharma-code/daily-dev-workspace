"""Tests for the SQLite store: idempotency, promotion and capacity changes."""

from datetime import datetime, timedelta, timezone

import pytest

from rsvp import CANCELLED, CONFIRMED, PENDING, REASON_EXPIRED, REASON_GUEST, WAITLISTED
from store import EventStore, NotFound, StoreError

T0 = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def store():
    with EventStore(":memory:") as event_store:
        yield event_store


@pytest.fixture()
def event(store):
    return store.create_event("Rooftop Session", capacity=2, hold_minutes=10, now=T0)


def guests(store, count, start=T0):
    emails = [f"g{i}@example.in" for i in range(1, count + 1)]
    for email in emails:
        store.reserve("rooftop-session", email, now=start)
    return emails


def status(store, email, now=T0):
    view = store.event_view("rooftop-session", now=now)
    return {item["email"]: item for item in view["reservations"]}[email]


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


def test_create_event_slugs_the_name_and_starts_empty(store):
    view = store.create_event("Rooftop  Session!", capacity=3, hold_minutes=15, now=T0)
    assert view["event"]["id"] == "rooftop-session"
    assert view["event"]["name"] == "Rooftop Session!"
    assert view["event"]["hold_minutes"] == 15
    assert view["seats"]["capacity"] == 3
    assert view["reservations"] == []


def test_create_event_rejects_a_duplicate_id(store, event):
    with pytest.raises(StoreError):
        store.create_event("Rooftop Session", capacity=2, now=T0)


def test_create_event_validates_its_fields(store):
    with pytest.raises(StoreError):
        store.create_event("   ", capacity=2)
    with pytest.raises(StoreError):
        store.create_event("Gig", capacity=0)
    with pytest.raises(StoreError):
        store.create_event("Gig", capacity=2, hold_minutes=0)
    with pytest.raises(StoreError):
        store.create_event("Gig", capacity=2, event_id="Not A Slug")


def test_unknown_event_is_not_found(store):
    with pytest.raises(NotFound):
        store.event_view("nope")
    with pytest.raises(NotFound):
        store.reserve("nope", "a@example.in")


def test_delete_event_removes_its_reservations(store, event):
    store.reserve("rooftop-session", "a@example.in", now=T0)
    assert store.delete_event("rooftop-session") is True
    assert store.delete_event("rooftop-session") is False
    assert store.list_events() == []


# ---------------------------------------------------------------------------
# Reserving
# ---------------------------------------------------------------------------


def test_free_seats_are_held_and_the_rest_queue(store, event):
    emails = guests(store, 4)
    view = store.event_view("rooftop-session", now=T0)
    rows = {item["email"]: item for item in view["reservations"]}
    assert rows[emails[0]]["status"] == PENDING
    assert rows[emails[1]]["status"] == PENDING
    assert rows[emails[2]]["status"] == WAITLISTED
    assert rows[emails[2]]["waitlist_position"] == 1
    assert rows[emails[3]]["waitlist_position"] == 2
    assert rows[emails[0]]["hold_until"] == "2026-12-11T12:10:00Z"
    assert view["seats"]["seats_left"] == 0


def test_reserving_twice_is_one_ticket(store, event):
    first = store.reserve("rooftop-session", "A@Example.in", "Aisha", now=T0)
    second = store.reserve("rooftop-session", "a@example.in", "Aisha Khan", now=T0)
    assert first["created"] is True
    assert second["created"] is False
    assert second["reservation"]["seq"] == first["reservation"]["seq"]
    assert second["reservation"]["name"] == "Aisha Khan"
    assert len(store.event_view("rooftop-session")["reservations"]) == 1


def test_reserve_cleans_the_address_and_falls_back_for_the_name(store, event):
    result = store.reserve("rooftop-session", "  Priya@Example.IN ", now=T0)
    assert result["reservation"]["email"] == "priya@example.in"
    assert result["reservation"]["name"] == "priya"


def test_reserve_rejects_a_bad_address(store, event):
    with pytest.raises(StoreError):
        store.reserve("rooftop-session", "not-an-email")


def test_a_cancelled_guest_rejoins_at_the_back_of_the_queue(store, event):
    emails = guests(store, 3)
    store.cancel("rooftop-session", emails[0], now=T0)
    rejoined = store.reserve("rooftop-session", emails[0], now=T0)
    assert rejoined["created"] is True
    assert rejoined["reservation"]["status"] == WAITLISTED
    assert rejoined["reservation"]["waitlist_position"] == 1
    assert rejoined["reservation"]["seq"] > status(store, emails[2])["seq"]


# ---------------------------------------------------------------------------
# Claiming
# ---------------------------------------------------------------------------


def test_claiming_turns_a_hold_into_a_seat(store, event):
    guests(store, 1)
    result = store.claim("rooftop-session", "g1@example.in", now=T0)
    assert result["claimed"] is True
    assert result["reservation"]["status"] == CONFIRMED
    assert result["reservation"]["hold_until"] is None


def test_claiming_twice_is_a_no_op(store, event):
    guests(store, 1)
    store.claim("rooftop-session", "g1@example.in", now=T0)
    again = store.claim("rooftop-session", "g1@example.in", now=T0)
    assert again["claimed"] is False
    assert again["reservation"]["status"] == CONFIRMED


def test_a_waitlisted_guest_cannot_claim(store, event):
    guests(store, 3)
    with pytest.raises(StoreError, match="waitlist"):
        store.claim("rooftop-session", "g3@example.in", now=T0)


def test_a_lapsed_hold_cannot_be_claimed(store, event):
    guests(store, 1)
    late = T0 + timedelta(minutes=11)
    with pytest.raises(StoreError, match="cancelled"):
        store.claim("rooftop-session", "g1@example.in", now=late)
    assert status(store, "g1@example.in", now=late)["reason"] == REASON_EXPIRED


def test_claiming_an_unknown_address_is_an_error(store, event):
    with pytest.raises(StoreError, match="no reservation"):
        store.claim("rooftop-session", "ghost@example.in", now=T0)


# ---------------------------------------------------------------------------
# Cancelling and expiry
# ---------------------------------------------------------------------------


def test_cancelling_a_seat_promotes_the_next_guest(store, event):
    emails = guests(store, 3)
    store.claim("rooftop-session", emails[0], now=T0)
    result = store.cancel("rooftop-session", emails[0], now=T0)
    assert result["cancelled"] is True
    assert result["reservation"]["reason"] == REASON_GUEST
    assert result["changes"]["promoted"] == [emails[2]]
    promoted = status(store, emails[2])
    assert promoted["status"] == PENDING
    assert promoted["hold_until"] == "2026-12-11T12:10:00Z"


def test_cancelling_a_waitlisted_guest_frees_no_seat(store, event):
    emails = guests(store, 3)
    result = store.cancel("rooftop-session", emails[2], now=T0)
    assert result["cancelled"] is True
    assert result["changes"]["promoted"] == []
    assert status(store, emails[1])["status"] == PENDING


def test_cancelling_twice_reports_no_change(store, event):
    guests(store, 1)
    store.cancel("rooftop-session", "g1@example.in", now=T0)
    again = store.cancel("rooftop-session", "g1@example.in", now=T0)
    assert again["cancelled"] is False


def test_expiry_is_settled_when_the_event_is_read(store, event):
    emails = guests(store, 3)
    store.claim("rooftop-session", emails[0], now=T0)
    later = T0 + timedelta(minutes=10, seconds=1)
    view = store.event_view("rooftop-session", now=later)
    rows = {item["email"]: item for item in view["reservations"]}
    assert rows[emails[1]]["status"] == CANCELLED
    assert rows[emails[1]]["reason"] == REASON_EXPIRED
    assert rows[emails[2]]["status"] == PENDING
    assert rows[emails[2]]["hold_until"] == "2026-12-11T12:20:01Z"


def test_tick_reports_who_expired_and_who_moved_up(store, event):
    emails = guests(store, 2)
    report = store.tick("rooftop-session", now=T0 + timedelta(minutes=11))
    assert report["expired"] == emails
    assert report["promoted"] == []
    assert report["at"] == "2026-12-11T12:11:00Z"


def test_a_confirmed_guest_never_expires(store, event):
    guests(store, 1)
    store.claim("rooftop-session", "g1@example.in", now=T0)
    view = store.event_view("rooftop-session", now=T0 + timedelta(days=3))
    assert view["reservations"][0]["status"] == CONFIRMED


# ---------------------------------------------------------------------------
# Capacity
# ---------------------------------------------------------------------------


def test_raising_capacity_promotes_immediately(store, event):
    emails = guests(store, 4)
    view = store.set_capacity("rooftop-session", 3, now=T0)
    rows = {item["email"]: item for item in view["reservations"]}
    assert rows[emails[2]]["status"] == PENDING
    assert rows[emails[3]]["status"] == WAITLISTED
    assert view["seats"]["seats_left"] == 0


def test_lowering_capacity_keeps_existing_holders_and_reports_overbooking(store, event):
    guests(store, 2)
    view = store.set_capacity("rooftop-session", 1, now=T0)
    assert view["seats"]["confirmed"] + view["seats"]["pending"] == 2
    assert view["seats"]["seats_left"] == 0
    assert view["seats"]["overbooked"] == 1


def test_set_capacity_validates_the_number(store, event):
    with pytest.raises(StoreError):
        store.set_capacity("rooftop-session", 0)


# ---------------------------------------------------------------------------
# Board
# ---------------------------------------------------------------------------


def test_board_summarises_every_event(store, event):
    guests(store, 3)
    store.create_event("Book Club", capacity=5, now=T0)
    board = store.board(now=T0)
    assert board["counts"] == {"events": 2, "seats": 7, "confirmed": 0, "waitlisted": 1}
    assert sorted(item["event"]["id"] for item in board["events"]) == [
        "book-club",
        "rooftop-session",
    ]
    assert board["now"] == "2026-12-11T12:00:00Z"


def test_events_survive_a_reopen(tmp_path):
    path = str(tmp_path / "rsvp.db")
    with EventStore(path) as first:
        first.create_event("Gig", capacity=1, now=T0)
        first.reserve("gig", "a@example.in", now=T0)
    with EventStore(path) as second:
        view = second.event_view("gig", now=T0)
        assert view["seats"]["pending"] == 1
        assert view["reservations"][0]["email"] == "a@example.in"
