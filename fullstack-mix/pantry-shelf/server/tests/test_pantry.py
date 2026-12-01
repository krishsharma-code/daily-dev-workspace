"""Tests for the pantry engine: dates, buckets, FEFO planning and summaries."""

from datetime import date

import pytest

from pantry import (
    PantryError,
    days_until,
    discard_plan,
    expiry_bucket,
    fefo_plan,
    format_day,
    normalise_quantity,
    normalise_unit,
    normalise_warn_days,
    parse_day,
    slugify,
    summarise,
    waste_summary,
)

TODAY = date(2026, 11, 25)


def batch(id_, remaining, expires_on=None, added_at="2026-11-01T00:00:00+00:00"):
    return {
        "id": id_,
        "remaining": remaining,
        "expires_on": expires_on,
        "added_at": added_at,
    }


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------


def test_parse_day_accepts_iso_text_and_dates():
    assert parse_day("2026-11-25") == TODAY
    assert parse_day(TODAY) == TODAY


@pytest.mark.parametrize("value", ["25-11-2026", "2026-13-01", "tomorrow", "", None])
def test_parse_day_rejects_anything_else(value):
    with pytest.raises(PantryError):
        parse_day(value)


def test_format_day_round_trips():
    assert format_day(parse_day("2026-11-25")) == "2026-11-25"


def test_days_until_is_signed_and_optional():
    assert days_until("2026-11-25", TODAY) == 0
    assert days_until("2026-11-30", TODAY) == 5
    assert days_until("2026-11-20", TODAY) == -5
    assert days_until(None, TODAY) is None
    assert days_until("", TODAY) is None


# ---------------------------------------------------------------------------
# Buckets
# ---------------------------------------------------------------------------


def test_bucket_boundaries():
    assert expiry_bucket(None, TODAY) == "none"
    assert expiry_bucket("2026-11-24", TODAY) == "expired"
    assert expiry_bucket("2026-11-25", TODAY) == "soon"
    assert expiry_bucket("2026-12-02", TODAY, warn_days=7) == "soon"
    assert expiry_bucket("2026-12-03", TODAY, warn_days=7) == "fresh"


def test_bucket_respects_a_custom_window():
    assert expiry_bucket("2026-12-02", TODAY, warn_days=1) == "fresh"
    assert expiry_bucket("2026-12-01", TODAY, warn_days=0) == "fresh"


def test_warn_days_rejects_negatives_and_floats():
    assert normalise_warn_days(None) == 7
    assert normalise_warn_days(3) == 3
    with pytest.raises(PantryError):
        normalise_warn_days(-1)
    with pytest.raises(PantryError):
        normalise_warn_days(2.5)


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


def test_slugify_collapses_punctuation():
    assert slugify("Basmati Rice") == "basmati-rice"
    assert slugify("  Greek  Yoghurt (500g) ") == "greek-yoghurt-500g"


def test_slugify_rejects_names_without_letters():
    with pytest.raises(PantryError):
        slugify("!!!")


def test_unit_must_be_known():
    assert normalise_unit("G") == "g"
    assert normalise_unit(" pcs ") == "pcs"
    with pytest.raises(PantryError):
        normalise_unit("litres")


@pytest.mark.parametrize("value", [0, -3, 1.5, "5", True, None])
def test_quantity_must_be_a_positive_whole_number(value):
    with pytest.raises(PantryError):
        normalise_quantity(value)


def test_quantity_accepts_positive_ints():
    assert normalise_quantity(1) == 1
    assert normalise_quantity(2500) == 2500


# ---------------------------------------------------------------------------
# FEFO
# ---------------------------------------------------------------------------


def test_fefo_takes_the_soonest_expiry_first():
    plan = fefo_plan(
        [
            batch("late", 500, "2027-01-10"),
            batch("early", 300, "2026-11-27"),
            batch("middle", 400, "2026-12-05"),
        ],
        500,
        TODAY,
    )
    assert plan["complete"] is True
    assert [(a["batch_id"], a["quantity"]) for a in plan["allocations"]] == [
        ("early", 300),
        ("middle", 200),
    ]
    assert plan["taken"] == 500
    assert plan["shortfall"] == 0


def test_fefo_puts_never_expiring_stock_last():
    plan = fefo_plan(
        [batch("dry", 1000, None), batch("fresh", 100, "2026-12-20")],
        150,
        TODAY,
    )
    assert [a["batch_id"] for a in plan["allocations"]] == ["fresh", "dry"]
    assert plan["allocations"][1]["quantity"] == 50


def test_fefo_breaks_ties_on_arrival_then_id():
    plan = fefo_plan(
        [
            batch("b", 100, "2026-12-01", added_at="2026-11-20T00:00:00+00:00"),
            batch("a", 100, "2026-12-01", added_at="2026-11-10T00:00:00+00:00"),
            batch("c", 100, "2026-12-01", added_at="2026-11-10T00:00:00+00:00"),
        ],
        300,
        TODAY,
    )
    assert [a["batch_id"] for a in plan["allocations"]] == ["a", "c", "b"]


def test_fefo_never_touches_expired_stock():
    plan = fefo_plan(
        [batch("old", 200, "2026-11-20"), batch("good", 150, "2026-12-10")],
        100,
        TODAY,
    )
    assert [a["batch_id"] for a in plan["allocations"]] == ["good"]
    assert plan["expired"] == 200
    assert plan["available"] == 150


def test_fefo_reports_a_shortfall_instead_of_half_filling():
    plan = fefo_plan([batch("good", 150, "2026-12-10")], 200, TODAY)
    assert plan["complete"] is False
    assert plan["taken"] == 150
    assert plan["shortfall"] == 50


def test_fefo_ignores_empty_batches():
    plan = fefo_plan([batch("spent", 0, "2026-11-27")], 10, TODAY)
    assert plan["allocations"] == []
    assert plan["available"] == 0
    assert plan["complete"] is False


def test_fefo_treats_a_batch_expiring_today_as_usable():
    plan = fefo_plan([batch("today", 100, "2026-11-25")], 100, TODAY)
    assert plan["complete"] is True


# ---------------------------------------------------------------------------
# Discarding
# ---------------------------------------------------------------------------


def test_discard_takes_expired_stock_first():
    plan = discard_plan(
        [batch("good", 100, "2026-12-10"), batch("old", 60, "2026-11-20")],
        100,
        TODAY,
    )
    assert [(a["batch_id"], a["quantity"]) for a in plan["allocations"]] == [
        ("old", 60),
        ("good", 40),
    ]


def test_discard_can_clear_a_whole_expired_batch():
    plan = discard_plan([batch("old", 60, "2026-11-20")], 60, TODAY)
    assert plan["complete"] is True
    assert plan["taken"] == 60


def test_discard_reports_a_shortfall_when_there_is_nothing_left():
    plan = discard_plan([batch("old", 10, "2026-11-20")], 25, TODAY)
    assert plan["complete"] is False
    assert plan["shortfall"] == 15


# ---------------------------------------------------------------------------
# Summaries
# ---------------------------------------------------------------------------


def test_summarise_splits_live_stock_into_buckets():
    stock = summarise(
        [
            batch("old", 50, "2026-11-20"),
            batch("soon", 70, "2026-11-28"),
            batch("fresh", 900, "2027-02-01"),
            batch("dry", 400, None),
            batch("spent", 0, "2026-11-21"),
        ],
        TODAY,
    )
    assert stock["total"] == 1420
    assert stock["expired"] == 50
    assert stock["soon"] == 70
    assert stock["fresh"] == 900
    assert stock["no_expiry"] == 400
    assert stock["batches"] == 4
    assert stock["next_expiry"] == "2026-11-20"
    assert stock["days_left"] == -5


def test_summarise_of_nothing_is_all_zeroes():
    stock = summarise([], TODAY)
    assert stock == {
        "total": 0,
        "batches": 0,
        "next_expiry": None,
        "days_left": None,
        "expired": 0,
        "soon": 0,
        "fresh": 0,
        "no_expiry": 0,
    }


def test_summarise_counts_a_batch_once():
    stock = summarise([batch("a", 10, "2026-12-10"), batch("b", 5, "2026-12-10")], TODAY)
    assert stock["total"] == 15
    assert stock["batches"] == 2
    assert stock["fresh"] == 15


# ---------------------------------------------------------------------------
# Waste
# ---------------------------------------------------------------------------


def test_waste_summary_counts_only_the_window():
    events = [
        {"kind": "consume", "quantity": 100, "day": "2026-11-24"},
        {"kind": "discard", "quantity": 50, "day": "2026-11-25"},
        {"kind": "consume", "quantity": 999, "day": "2026-09-01"},
    ]
    summary = waste_summary(events, TODAY, days=30)
    assert summary["consumed"] == 100
    assert summary["discarded"] == 50
    assert summary["percent"] == 33.3
    assert summary["window"] == {"start": "2026-10-27", "end": "2026-11-25", "days": 30}


def test_waste_summary_includes_the_first_day_of_the_window():
    summary = waste_summary([{"kind": "discard", "quantity": 5, "day": "2026-10-27"}], TODAY)
    assert summary["discarded"] == 5


def test_waste_summary_with_no_events_is_zero_percent():
    assert waste_summary([], TODAY)["percent"] == 0.0


def test_waste_summary_ignores_other_event_kinds_and_bad_days():
    events = [
        {"kind": "restock", "quantity": 500, "day": "2026-11-20"},
        {"kind": "discard", "quantity": 5, "day": "not-a-day"},
    ]
    assert waste_summary(events, TODAY)["discarded"] == 0


def test_waste_summary_rejects_a_bad_window():
    with pytest.raises(PantryError):
        waste_summary([], TODAY, days=0)
