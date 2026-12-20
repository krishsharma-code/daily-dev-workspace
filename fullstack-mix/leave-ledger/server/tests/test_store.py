"""Tests for the SQLite store: accrual, booking, approval, cancel, rollover."""

import pytest

from store import LeaveStore, NotFound, StoreError

AS_OF = "2026-12-20"
HOLIDAYS = [
    {"on": "2026-10-02", "name": "Gandhi Jayanti"},
    {"on": "2026-11-08", "name": "Diwali"},
    {"on": "2026-12-25", "name": "Christmas"},
]


@pytest.fixture()
def store():
    ledger = LeaveStore()
    ledger.set_holidays(HOLIDAYS)
    yield ledger
    ledger.close()


@pytest.fixture()
def priya(store):
    """Joins 1 January 2026: 1.5 days a month, 12 carried, no negative allowed."""
    return store.add_employee("priya-nair", "Priya Nair", "2026-01-01", 1.5, 12, 3, 0)


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------


def test_add_employee_returns_the_stored_policy(store):
    person = store.add_employee("rahul-verma", "Rahul Verma", "2026-08-17", 1.5, 12, 3, 2)
    assert person["code"] == "rahul-verma"
    assert person["joined_on"] == "2026-08-17"
    assert person["max_negative"] == 2.0
    assert store.get_employee("rahul-verma")["name"] == "Rahul Verma"
    assert store.get_employee(person["id"])["code"] == "rahul-verma"


def test_employee_codes_are_slugified_and_unique(store):
    person = store.add_employee("Priya Nair!", "Priya Nair", "2026-01-01")
    assert person["code"] == "priya-nair"
    with pytest.raises(StoreError, match="already taken"):
        store.add_employee("priya-nair", "Someone Else", "2026-02-01")


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"code": "x", "name": "", "joined_on": "2026-01-01"}, "name is required"),
        ({"code": "x", "name": "X", "joined_on": "someday"}, "joined_on"),
        ({"code": "x", "name": "X", "joined_on": "2026-01-01", "monthly_accrual": 40},
         "monthly_accrual"),
        ({"code": "x", "name": "X", "joined_on": "2026-01-01", "carry_cap": -1},
         "carry_cap"),
        ({"code": "x", "name": "X", "joined_on": "2026-01-01", "carry_months": 24},
         "carry_months"),
        ({"code": "x", "name": "X", "joined_on": "2026-01-01", "max_negative": 99},
         "max_negative"),
        ({"code": "!!!", "name": "X", "joined_on": "2026-01-01"}, "employee code"),
    ],
)
def test_add_employee_rejects_bad_input(store, kwargs, message):
    with pytest.raises(StoreError, match=message):
        store.add_employee(**kwargs)


def test_unknown_employee_raises_not_found(store):
    with pytest.raises(NotFound):
        store.balance("nobody")


def test_delete_employee_removes_their_ledger(store, priya):
    store.accrue("priya-nair", AS_OF)
    assert store.delete_employee("priya-nair") is True
    assert store.get_employee("priya-nair") is None
    assert store.delete_employee("priya-nair") is False
    assert store.list_requests() == []


# ---------------------------------------------------------------------------
# Accrual
# ---------------------------------------------------------------------------


def test_accrue_credits_every_month_from_the_joining_month(store, priya):
    result = store.accrue("priya-nair", AS_OF)
    # January to December 2026 inclusive: twelve lots of 1.5.
    assert result["created"] == 12
    assert result["days"] == 18.0
    assert result["balance"]["available"] == 18.0
    assert result["lots"][0]["credited_on"] == "2026-01-01"
    assert result["lots"][-1]["expires_on"] == "2026-12-31"


def test_accrue_is_idempotent(store, priya):
    first = store.accrue("priya-nair", AS_OF)
    second = store.accrue("priya-nair", AS_OF)
    assert (first["created"], second["created"]) == (12, 0)
    assert second["balance"]["available"] == 18.0


def test_accrue_prorates_the_joining_month(store):
    store.add_employee("sam-fernandes", "Sam Fernandes", "2026-09-15", 1.5)
    result = store.accrue("sam-fernandes", "2026-09-30")
    # September 2026 has 22 working days; 12 of them fall on or after the 15th.
    assert result["lots"] == [
        {"credited_on": "2026-09-01", "expires_on": "2026-12-31", "days": 0.82}
    ]


def test_accrual_of_a_month_that_has_already_expired_lapses_at_once(store):
    store.add_employee("late-joiner", "Late Joiner", "2026-03-02", 1.5)
    result = store.accrue("late-joiner", "2027-02-10")
    # The 2026 lots expired on 31 December; only January and February 2027 live.
    assert result["balance"]["available"] == 3.0
    assert result["balance"]["lapsed"] == 15.0  # ten 2026 months, 1.5 each


def test_grant_adds_a_lot_that_expires_when_told(store, priya):
    result = store.grant("priya-nair", 2, "2026-12-31", "comp-off for the launch")
    assert result["lot"]["source"] == "grant"
    assert result["lot"]["expires_on"] == "2026-12-31"
    assert result["balance"]["available"] == 2.0


def test_grant_refuses_an_expiry_in_the_past(store, priya):
    with pytest.raises(StoreError, match="past"):
        store.grant("priya-nair", 1, "2020-01-01")


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


def test_request_counts_working_days_and_starts_pending(store, priya):
    store.accrue("priya-nair", AS_OF)
    result = store.request("priya-nair", "2026-12-21", "2026-12-27", reason="break")
    # Mon 21 to Sun 27 December, minus the Christmas holiday: four days.
    assert result["request"]["days"] == 4.0
    assert result["request"]["status"] == "pending"
    assert result["balance"]["available"] == 18.0  # nothing drawn yet
    assert result["balance"]["pending"] == 4.0
    assert result["balance"]["free"] == 14.0


def test_request_is_refused_when_the_balance_cannot_cover_it(store, priya):
    store.accrue("priya-nair", "2026-03-31")  # three months: 4.5 days
    with pytest.raises(StoreError, match="cannot be booked"):
        store.request("priya-nair", "2026-03-02", "2026-03-13")


def test_request_overlapping_an_existing_one_is_refused(store, priya):
    store.accrue("priya-nair", AS_OF)
    store.request("priya-nair", "2026-12-21", "2026-12-23")
    with pytest.raises(StoreError, match="overlaps request"):
        store.request("priya-nair", "2026-12-23", "2026-12-24")


def test_a_rejected_request_frees_the_days_for_another(store, priya):
    store.accrue("priya-nair", AS_OF)
    first = store.request("priya-nair", "2026-12-21", "2026-12-23")
    store.reject(first["request"]["id"], "team offsite")
    assert store.balance("priya-nair", AS_OF)["free"] == 18.0
    again = store.request("priya-nair", "2026-12-21", "2026-12-23")
    assert again["request"]["status"] == "pending"


def test_a_half_day_request_costs_half_a_day(store, priya):
    store.accrue("priya-nair", AS_OF)
    result = store.request("priya-nair", "2026-12-22", portion="half")
    assert result["request"]["days"] == 0.5


def test_request_on_a_holiday_weekend_is_refused(store, priya):
    store.accrue("priya-nair", AS_OF)
    with pytest.raises(StoreError, match="no working days"):
        store.request("priya-nair", "2026-12-25", "2026-12-27")


def test_approve_draws_the_soonest_expiring_lot_first(store, priya):
    store.accrue("priya-nair", AS_OF)
    booked = store.request("priya-nair", "2026-12-21", "2026-12-22")
    result = store.approve(booked["request"]["id"], AS_OF)
    assert result["request"]["status"] == "approved"
    # Every 2026 lot expires on the same day, so the draws come from the two
    # latest months and never from a lot that expires later.
    assert {entry["expires_on"] for entry in result["draws"]} == {"2026-12-31"}
    assert sum(entry["days"] for entry in result["draws"]) == 2.0
    assert result["balance"]["available"] == 16.0
    assert result["balance"]["approved"] == 2.0
    assert result["balance"]["pending"] == 0.0


def test_approving_twice_is_refused(store, priya):
    store.accrue("priya-nair", AS_OF)
    booked = store.request("priya-nair", "2026-12-21", "2026-12-22")
    store.approve(booked["request"]["id"], AS_OF)
    with pytest.raises(StoreError, match="not pending"):
        store.approve(booked["request"]["id"], AS_OF)


def test_cancel_puts_the_days_back_into_the_same_lots(store, priya):
    store.accrue("priya-nair", AS_OF)
    booked = store.request("priya-nair", "2026-12-21", "2026-12-23")
    store.approve(booked["request"]["id"], AS_OF)
    before = {lot["id"]: lot["remaining"] for lot in store.balance("priya-nair", AS_OF)["lots"]}
    result = store.cancel(booked["request"]["id"])
    after = {lot["id"]: lot["remaining"] for lot in result["balance"]["lots"]}
    assert result["request"]["status"] == "cancelled"
    assert result["balance"]["available"] == 18.0
    assert result["balance"]["approved"] == 0.0
    assert all(after[lot_id] >= before[lot_id] for lot_id in before)


def test_a_negative_balance_is_allowed_only_up_to_the_policy(store):
    store.add_employee("rahul-verma", "Rahul Verma", "2026-12-01", 1.5, 12, 3, 2)
    store.accrue("rahul-verma", AS_OF)  # one month: 1.5 days
    booked = store.request("rahul-verma", "2026-12-21", "2026-12-23")  # 3 days
    result = store.approve(booked["request"]["id"], AS_OF)
    assert result["request"]["uncovered"] == 1.5
    assert result["balance"]["overdraft"] == 1.5
    assert result["balance"]["available"] == 0.0
    assert result["balance"]["free"] == -1.5


def test_approval_is_refused_when_the_days_lapsed_before_it_was_signed_off(store):
    store.add_employee("no-slack", "No Slack", "2026-10-01", 1.5, 12, 3, 0)
    store.accrue("no-slack", AS_OF)  # 4.5 days, all expiring 2026-12-31
    booked = store.request("no-slack", "2026-12-28", "2026-12-31")
    with pytest.raises(StoreError, match="may not go negative"):
        # Approved in the new year: every lot the booking relied on has expired.
        store.approve(booked["request"]["id"], "2027-01-02")
    assert store.list_requests("pending")[0]["id"] == booked["request"]["id"]


def test_unknown_request_ids_are_not_found(store):
    with pytest.raises(NotFound):
        store.approve(999)
    with pytest.raises(StoreError):
        store.approve("not-a-number")


# ---------------------------------------------------------------------------
# Expiry and year end
# ---------------------------------------------------------------------------


def test_expired_lots_are_not_spendable(store, priya):
    store.accrue("priya-nair", AS_OF)
    # On 1 January 2027 every 2026 lot has expired.
    balance = store.balance("priya-nair", "2027-01-01")
    assert balance["available"] == 0.0
    assert balance["lapsed"] == 18.0


def test_rollover_carries_the_cap_and_lapses_the_surplus(store, priya):
    store.accrue("priya-nair", AS_OF)
    report = store.rollover("priya-nair", 2026, "2027-01-02")
    assert report["already"] is False
    assert report["leftover"] == 18.0
    assert report["carried"] == 12.0
    assert report["lapsed"] == 6.0
    assert report["expires_on"] == "2027-03-31"


def test_rollover_runs_once(store, priya):
    store.accrue("priya-nair", AS_OF)
    store.rollover("priya-nair", 2026, "2027-01-02")
    again = store.rollover("priya-nair", 2026, "2027-02-02")
    assert again["already"] is True
    assert again["carried"] == 12.0
    assert store.balance("priya-nair", "2027-02-02")["available"] == 12.0


def test_carried_days_expire_after_their_window(store, priya):
    store.accrue("priya-nair", AS_OF)
    store.rollover("priya-nair", 2026, "2027-01-02")
    assert store.balance("priya-nair", "2027-03-31")["available"] == 12.0
    after = store.balance("priya-nair", "2027-04-01")
    assert after["available"] == 0.0
    assert after["lapsed"] == 18.0  # 6 capped away + 12 carried and lost


def test_rollover_records_days_that_expired_earlier_in_the_year(store):
    store.add_employee("sam-fernandes", "Sam Fernandes", "2026-01-05", 1.5, 12, 1, 0)
    store.accrue("sam-fernandes", AS_OF)
    # A carry lot from 2025 that ran out in January 2026 is stale by year end.
    store.grant("sam-fernandes", 2, "2026-12-31", "manual")
    report = store.rollover("sam-fernandes", 2026, "2027-01-02")
    assert report["carried"] == 12.0


def test_a_second_year_of_accrual_starts_from_zero_again(store, priya):
    store.accrue("priya-nair", AS_OF)
    store.rollover("priya-nair", 2026, "2027-01-02")
    store.accrue("priya-nair", "2027-02-10")
    balance = store.balance("priya-nair", "2027-02-10")
    assert balance["available"] == 15.0  # 12 carried + January and February


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


def test_board_summarises_the_whole_ledger(store, priya):
    store.add_employee("aisha-khan", "Aisha Khan", "2026-06-01", 2, 30, 6, 5)
    store.accrue("priya-nair", AS_OF)
    store.accrue("aisha-khan", AS_OF)
    board = store.board(AS_OF)
    assert board["as_of"] == AS_OF
    assert board["counts"]["employees"] == 2
    assert board["counts"]["available"] == 32.0  # 18 + 7 months at 2 days
    assert board["holidays"][0]["name"] == "Gandhi Jayanti"
    assert [person["employee"]["code"] for person in board["employees"]] == [
        "aisha-khan",
        "priya-nair",
    ]


def test_balance_reports_the_next_lot_to_expire(store, priya):
    store.accrue("priya-nair", AS_OF)
    balance = store.balance("priya-nair", AS_OF)
    assert balance["next_expiry"] == {"on": "2026-12-31", "days": 18.0}


def test_holidays_replace_the_calendar(store, priya):
    assert len(store.list_holidays()) == 3
    store.set_holidays([{"on": "2026-12-31", "name": "Year end"}])
    assert store.list_holidays() == [{"on": "2026-12-31", "name": "Year end"}]
    added = store.add_holiday("2027-01-01", "New Year")
    assert added["on"] == "2027-01-01"


def test_the_ledger_survives_a_reopen(tmp_path):
    path = str(tmp_path / "ledger.db")
    first = LeaveStore(path)
    first.add_employee("priya-nair", "Priya Nair", "2026-01-01", 1.5, 12, 3, 0)
    first.accrue("priya-nair", AS_OF)
    first.close()

    second = LeaveStore(path)
    try:
        assert second.balance("priya-nair", AS_OF)["available"] == 18.0
    finally:
        second.close()
