"""Tests for the pure leave engine: dates, accrual, draws, expiry, carry."""

from datetime import date

import pytest

from leave import (
    DEFAULT_WEEKEND,
    EPS,
    FULL,
    HALF,
    SOURCE_ACCRUAL,
    SOURCE_CARRY,
    Draw,
    LeaveError,
    Lot,
    accrual_for_month,
    add_months,
    apply_draws,
    available,
    carry_expiry,
    draw,
    format_date,
    leave_year,
    month_end,
    month_start,
    months_between,
    overlaps,
    parse_date,
    request_days,
    round_days,
    rollover_plan,
    working_days,
    year_end,
)

HOLIDAYS = frozenset({date(2026, 1, 26), date(2026, 10, 2)})


def lot(lot_id, remaining, expires_on, credited_on=date(2026, 1, 1), days=None,
        source=SOURCE_ACCRUAL):
    return Lot(
        id=lot_id,
        days=remaining if days is None else days,
        remaining=remaining,
        credited_on=credited_on,
        expires_on=expires_on,
        source=source,
    )


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------


def test_parse_date_accepts_iso_date_and_timestamp():
    assert parse_date("2026-12-31") == date(2026, 12, 31)
    assert parse_date("2026-12-31T09:30:00+05:30") == date(2026, 12, 31)


@pytest.mark.parametrize("bad", [None, "", "31-12-2026", "2026-13-01", "tomorrow"])
def test_parse_date_rejects_junk(bad):
    with pytest.raises(LeaveError):
        parse_date(bad, where="start_on")


def test_parse_date_names_the_field_in_the_error():
    with pytest.raises(LeaveError, match="start_on"):
        parse_date("nope", where="start_on")


def test_month_helpers_handle_leap_years_and_clamping():
    assert month_start(date(2026, 5, 17)) == date(2026, 5, 1)
    assert month_end(date(2026, 2, 1)) == date(2026, 2, 28)
    assert month_end(date(2024, 2, 1)) == date(2024, 2, 29)
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 12, 15), 1) == date(2027, 1, 15)
    assert add_months(date(2026, 1, 15), -1) == date(2025, 12, 15)


def test_months_between_is_inclusive_of_both_ends():
    assert months_between(date(2026, 10, 20), date(2027, 1, 3)) == [
        date(2026, 10, 1),
        date(2026, 11, 1),
        date(2026, 12, 1),
        date(2027, 1, 1),
    ]
    assert months_between(date(2026, 5, 1), date(2026, 4, 1)) == []


def test_leave_year_and_year_end_are_calendar():
    assert leave_year(date(2026, 12, 31)) == 2026
    assert year_end(2026) == date(2026, 12, 31)
    assert carry_expiry(2026, 3) == date(2027, 3, 31)
    assert carry_expiry(2026, 6) == date(2027, 6, 30)
    # A zero-month carry still gets one month, never an expiry before it is credited.
    assert carry_expiry(2026, 0) == date(2027, 1, 31)


def test_round_days_is_two_decimals_and_folds_negative_zero():
    assert round_days(1.5 * 12 / 22) == 0.82
    assert round_days(0.0) == 0.0
    assert round_days(-0.0000001) == 0.0


# ---------------------------------------------------------------------------
# Working days
# ---------------------------------------------------------------------------


def test_working_days_skips_weekends_and_holidays():
    # September 2026 has 22 weekdays and no holidays in the set.
    assert working_days(date(2026, 9, 1), date(2026, 9, 30)) == 22
    # A Monday-to-Friday week is five days.
    assert working_days(date(2026, 12, 21), date(2026, 12, 25)) == 5
    # ... and loses a day to a holiday on it.
    assert working_days(date(2026, 12, 21), date(2026, 12, 25),
                        {date(2026, 12, 25)}) == 4


def test_working_days_of_a_weekend_is_zero():
    assert working_days(date(2026, 12, 19), date(2026, 12, 20)) == 0


def test_working_days_rejects_a_reversed_range():
    with pytest.raises(LeaveError):
        working_days(date(2026, 12, 20), date(2026, 12, 1))


def test_working_days_can_treat_friday_as_the_weekend():
    weekend = frozenset({4, 5})
    assert working_days(date(2026, 12, 18), date(2026, 12, 20), (), weekend) == 1


def test_overlaps_includes_touching_ends():
    assert overlaps(date(2026, 1, 1), date(2026, 1, 5), date(2026, 1, 5), date(2026, 1, 9))
    assert not overlaps(date(2026, 1, 1), date(2026, 1, 4), date(2026, 1, 5), date(2026, 1, 9))


# ---------------------------------------------------------------------------
# Accrual
# ---------------------------------------------------------------------------


def test_accrual_for_a_full_month_is_the_monthly_amount():
    assert accrual_for_month(date(2026, 9, 1), date(2026, 1, 5), 1.5) == 1.5


def test_accrual_is_pro_rated_by_working_days_for_a_mid_month_joiner():
    # September 2026: 22 working days, 12 of them on or after the 15th.
    assert accrual_for_month(date(2026, 9, 1), date(2026, 9, 15), 1.5) == 0.82


def test_accrual_is_zero_before_the_joining_month():
    assert accrual_for_month(date(2026, 8, 1), date(2026, 9, 15), 1.5) == 0.0


def test_accrual_is_zero_for_a_joiner_who_lands_only_on_a_weekend():
    # 2026-10-31 is a Saturday, so a joiner that day works none of the month.
    assert accrual_for_month(date(2026, 10, 1), date(2026, 10, 31), 1.5) == 0.0


def test_a_weekend_joiner_still_earns_the_rest_of_the_month():
    # Joining on Saturday 26 December 2026 still leaves four working days.
    assert accrual_for_month(date(2026, 12, 1), date(2026, 12, 26), 1.5) == 0.26


def test_accrual_of_zero_policy_stays_zero():
    assert accrual_for_month(date(2026, 9, 1), date(2026, 1, 1), 0) == 0.0


# ---------------------------------------------------------------------------
# Lots and draws
# ---------------------------------------------------------------------------


def test_lot_is_live_only_between_credit_and_expiry():
    entry = lot(1, 5, date(2026, 12, 31), credited_on=date(2026, 3, 1))
    assert not entry.live_at(date(2026, 2, 28))
    assert entry.live_at(date(2026, 3, 1))
    assert entry.live_at(date(2026, 12, 31))
    assert not entry.live_at(date(2027, 1, 1))


def test_lot_with_nothing_left_is_not_live():
    assert not lot(1, 0, date(2026, 12, 31)).live_at(date(2026, 6, 1))


def test_available_ignores_expired_and_uncredited_lots():
    lots = [
        lot(1, 5, date(2026, 12, 31)),
        lot(2, 4, date(2026, 3, 31)),  # expired by June
        lot(3, 2, date(2026, 12, 31), credited_on=date(2026, 12, 1)),  # not yet credited
    ]
    assert available(lots, date(2026, 6, 1)) == 5


def test_draw_takes_the_soonest_expiring_lot_first():
    lots = [
        lot(1, 10, date(2026, 12, 31), source=SOURCE_ACCRUAL),
        lot(2, 5, date(2026, 3, 31), source=SOURCE_CARRY),
    ]
    draws, uncovered = draw(lots, 6, date(2026, 1, 5))
    assert [(entry.lot_id, entry.days) for entry in draws] == [(2, 5), (1, 1)]
    assert uncovered == 0.0


def test_draw_breaks_an_expiry_tie_on_the_credit_date():
    lots = [
        lot(1, 5, date(2026, 12, 31), credited_on=date(2026, 6, 1)),
        lot(2, 5, date(2026, 12, 31), credited_on=date(2026, 1, 1)),
    ]
    draws, _ = draw(lots, 1, date(2026, 6, 15))
    assert draws[0].lot_id == 2


def test_draw_reports_the_shortfall_instead_of_raising():
    draws, uncovered = draw([lot(1, 3, date(2026, 12, 31))], 5, date(2026, 6, 1))
    assert [(entry.lot_id, entry.days) for entry in draws] == [(1, 3)]
    assert uncovered == 2.0


def test_draw_ignores_an_expired_lot():
    lots = [lot(1, 4, date(2026, 3, 31)), lot(2, 2, date(2026, 12, 31))]
    draws, uncovered = draw(lots, 3, date(2026, 4, 1))
    assert [(entry.lot_id, entry.days) for entry in draws] == [(2, 2)]
    assert uncovered == 1.0


def test_draw_refuses_a_zero_or_negative_ask():
    for need in (0, -1):
        with pytest.raises(LeaveError):
            draw([lot(1, 5, date(2026, 12, 31))], need, date(2026, 6, 1))


def test_draw_handles_half_days_without_float_drift():
    lots = [lot(1, 0.5, date(2026, 12, 31)), lot(2, 0.5, date(2026, 12, 31))]
    draws, uncovered = draw(lots, 1.0, date(2026, 6, 1))
    assert [entry.days for entry in draws] == [0.5, 0.5]
    assert uncovered == 0.0


def test_apply_draws_reduces_each_lot_and_never_goes_negative():
    lots = [lot(1, 2, date(2026, 12, 31)), lot(2, 5, date(2026, 12, 31))]
    after = apply_draws(lots, [Draw(1, 2.0, date(2026, 12, 31)), Draw(2, 1.5, date(2026, 12, 31))])
    assert [entry.remaining for entry in after] == [0.0, 3.5]
    assert after[0].days == 2  # the original size is history, not a running total


def test_apply_draws_leaves_untouched_lots_alone():
    lots = [lot(1, 5, date(2026, 12, 31)), lot(2, 5, date(2026, 12, 31))]
    after = apply_draws(lots, [Draw(2, 1.0, date(2026, 12, 31))])
    assert after[0].remaining == 5
    assert after[1].remaining == 4


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


def test_request_days_counts_only_working_days():
    # Monday 21 December to Friday 25 December 2026, with Christmas off.
    assert request_days(date(2026, 12, 21), date(2026, 12, 27),
                        FULL, {date(2026, 12, 25)}) == 4.0


def test_a_half_day_is_half_a_day():
    assert request_days(date(2026, 12, 21), date(2026, 12, 21), HALF) == 0.5


def test_a_half_day_must_be_one_working_date():
    with pytest.raises(LeaveError, match="single date"):
        request_days(date(2026, 12, 21), date(2026, 12, 22), HALF)
    with pytest.raises(LeaveError, match="working day"):
        request_days(date(2026, 12, 19), date(2026, 12, 19), HALF)


def test_a_range_with_no_working_days_is_refused():
    with pytest.raises(LeaveError, match="no working days"):
        request_days(date(2026, 12, 19), date(2026, 12, 20))


def test_request_days_refuses_an_unknown_portion_and_a_reversed_range():
    with pytest.raises(LeaveError):
        request_days(date(2026, 12, 21), date(2026, 12, 21), "quarter")
    with pytest.raises(LeaveError):
        request_days(date(2026, 12, 22), date(2026, 12, 21))


def test_default_weekend_is_saturday_and_sunday():
    assert DEFAULT_WEEKEND == frozenset({5, 6})


# ---------------------------------------------------------------------------
# Year end
# ---------------------------------------------------------------------------


def test_rollover_carries_up_to_the_cap_and_lapses_the_rest():
    lots = [
        lot(1, 10, date(2026, 12, 31)),
        lot(2, 5, date(2026, 12, 31), source=SOURCE_CARRY),
    ]
    plan = rollover_plan(lots, 2026, carry_cap=12, carry_months=3)
    assert plan["leftover"] == 15.0
    assert plan["carried"] == 12.0
    assert plan["lapsed"] == 3.0
    assert plan["credits_on"] == "2027-01-01"
    assert plan["expires_on"] == "2027-03-31"
    assert plan["carry_lots"] == [1, 2]


def test_rollover_with_no_cap_lapses_everything():
    plan = rollover_plan([lot(1, 8, date(2026, 12, 31))], 2026, carry_cap=0)
    assert (plan["carried"], plan["lapsed"]) == (0.0, 8.0)


def test_rollover_reports_days_that_expired_earlier_as_stale():
    lots = [
        lot(1, 4, date(2026, 3, 31), source=SOURCE_CARRY),
        lot(2, 6, date(2026, 12, 31)),
    ]
    plan = rollover_plan(lots, 2026, carry_cap=30)
    assert plan["stale"] == 4.0
    assert plan["stale_lots"] == [1]
    assert plan["leftover"] == 6.0
    assert plan["carried"] == 6.0


def test_rollover_of_a_year_with_nothing_left_carries_nothing():
    plan = rollover_plan([lot(1, 0, date(2026, 12, 31))], 2026, carry_cap=30)
    assert plan["leftover"] == 0.0
    assert plan["carried"] == 0.0


def test_rollover_ignores_lots_from_other_years():
    lots = [lot(1, 5, date(2027, 12, 31)), lot(2, 3, date(2026, 12, 31))]
    plan = rollover_plan(lots, 2026, carry_cap=30)
    assert plan["leftover"] == 3.0
    assert plan["carry_lots"] == [2]


def test_format_date_is_iso():
    assert format_date(date(2026, 1, 5)) == "2026-01-05"


def test_epsilon_is_tight_enough_for_half_days():
    assert EPS < 0.5
