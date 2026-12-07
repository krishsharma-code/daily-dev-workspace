"""Tests for the rota engine: dates, weekdays, fairness and shortfalls."""

from datetime import date

import pytest

from rota import (
    MAX_SLOTS_PER_DAY,
    MAX_SPAN_DAYS,
    RotaError,
    build_roster,
    coerce_max_shifts,
    format_day,
    normalise_people,
    normalise_weekdays,
    parse_day,
)


def team(*names, **caps):
    people = []
    for name in names:
        people.append({"id": name, "name": name.title(), "max_shifts": caps.get(name)})
    return people


# -- date helpers ---------------------------------------------------------


def test_parse_day_accepts_iso_strings_and_dates():
    assert parse_day("2026-12-07") == date(2026, 12, 7)
    assert parse_day(date(2026, 1, 2)) == date(2026, 1, 2)
    assert format_day(date(2026, 1, 2)) == "2026-01-02"


@pytest.mark.parametrize("bad", ["", "07-12-2026", "2026-13-01", "tomorrow", None])
def test_parse_day_rejects_bad_input(bad):
    with pytest.raises(RotaError):
        parse_day(bad)


# -- weekday normalisation -------------------------------------------------


def test_weekdays_default_to_every_day():
    assert normalise_weekdays() == (0, 1, 2, 3, 4, 5, 6)
    assert normalise_weekdays("daily") == (0, 1, 2, 3, 4, 5, 6)
    assert normalise_weekdays("") == (0, 1, 2, 3, 4, 5, 6)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("mon,wed,fri", (0, 2, 4)),
        ("MON, Wed", (0, 2)),
        ("monday", (0,)),
        ("0,2,4", (0, 2, 4)),
        ([3, 1], (1, 3)),
        ([0, "sun"], (0, 6)),
        (["tue", "tue"], (1,)),
    ],
)
def test_weekdays_accept_names_numbers_and_lists(value, expected):
    assert normalise_weekdays(value) == expected


@pytest.mark.parametrize("bad", ["funday", "7", [-1], [True], 3, object()])
def test_weekdays_reject_bad_input(bad):
    with pytest.raises(RotaError):
        normalise_weekdays(bad)


# -- person normalisation --------------------------------------------------


def test_people_need_ids():
    with pytest.raises(RotaError, match="non-empty id"):
        normalise_people([{"name": "Asha"}])


def test_people_ids_must_be_unique():
    with pytest.raises(RotaError, match="duplicate person id"):
        normalise_people([{"id": "asha"}, {"id": "asha"}])


def test_person_name_defaults_to_id():
    people = normalise_people([{"id": "asha"}])
    assert people[0].name == "asha"


def test_person_unavailable_accepts_a_single_date():
    people = normalise_people([{"id": "asha", "unavailable": "2026-12-09"}])
    assert people[0].unavailable == frozenset({date(2026, 12, 9)})


@pytest.mark.parametrize("cap", [-1, 1.5, "2", True])
def test_max_shifts_rejects_bad_values(cap):
    with pytest.raises(RotaError):
        coerce_max_shifts(cap)


def test_max_shifts_allows_zero_and_none():
    assert coerce_max_shifts(0) == 0
    assert coerce_max_shifts(None) is None


def test_empty_team_is_rejected():
    with pytest.raises(RotaError, match="at least one person"):
        build_roster([], "2026-12-07", "2026-12-13")


# -- scheduling ------------------------------------------------------------


def test_round_robin_balances_a_week():
    roster = build_roster(team("a", "b", "c"), "2026-12-07", "2026-12-13")

    assert [day["day"] for day in roster["days"]][0] == "2026-12-07"
    assert len(roster["days"]) == 7
    assert roster["report"]["unfilled"] == 0
    assert roster["report"]["spread"] <= 1

    names = [day["slots"][0]["person_id"] for day in roster["days"]]
    assert names == ["a", "b", "c", "a", "b", "c", "a"]
    counts = {entry["id"]: entry["shifts"] for entry in roster["report"]["per_person"]}
    assert counts == {"a": 3, "b": 2, "c": 2}


def test_scheduling_is_deterministic():
    first = build_roster(team("a", "b", "c"), "2026-12-07", "2026-12-20")
    second = build_roster(team("a", "b", "c"), "2026-12-07", "2026-12-20")
    assert first == second


def test_unavailable_people_are_skipped():
    people = [
        {"id": "a", "name": "A", "unavailable": ["2026-12-07"]},
        {"id": "b", "name": "B"},
    ]
    roster = build_roster(people, "2026-12-07", "2026-12-08")
    first_day = roster["days"][0]["slots"][0]
    assert first_day["person_id"] == "b"
    assert roster["assignments"][0]["day"] == "2026-12-07"


def test_shift_caps_are_respected_and_slots_can_run_out():
    people = [{"id": "a", "name": "A", "max_shifts": 1}, {"id": "b", "name": "B", "max_shifts": 1}]
    roster = build_roster(people, "2026-12-07", "2026-12-10")

    assert roster["report"]["filled"] == 2
    assert roster["report"]["unfilled"] == 2
    reasons = {
        slot["reason"]
        for day in roster["days"]
        for slot in day["slots"]
        if slot["person_id"] is None
    }
    assert reasons == {"every shift limit has been reached"}
    assert roster["report"]["warnings"][0].startswith("2026-12-09")


def test_zero_cap_person_is_never_scheduled():
    people = [{"id": "a", "name": "A", "max_shifts": 0}, {"id": "b", "name": "B"}]
    roster = build_roster(people, "2026-12-07", "2026-12-08")
    assert {a["person_id"] for a in roster["assignments"]} == {"b"}


def test_unfilled_reason_when_everyone_is_away():
    people = [
        {"id": "a", "name": "A", "unavailable": ["2026-12-08"]},
        {"id": "b", "name": "B", "unavailable": ["2026-12-08"]},
    ]
    roster = build_roster(people, "2026-12-08", "2026-12-08")
    slot = roster["days"][0]["slots"][0]
    assert slot["person_id"] is None
    assert slot["reason"] == "everyone is unavailable on this day"


def test_unfilled_reason_for_mixed_away_and_capped():
    people = [
        {"id": "a", "name": "A", "max_shifts": 1},
        {"id": "b", "name": "B", "unavailable": ["2026-12-09"]},
    ]
    roster = build_roster(people, "2026-12-07", "2026-12-09")
    slot = roster["days"][-1]["slots"][0]
    assert slot["reason"] == "everyone left is either away or at their shift limit"


def test_two_slots_a_day_use_different_people():
    roster = build_roster(team("a", "b"), "2026-12-07", "2026-12-08", slots_per_day=2)
    for day in roster["days"]:
        ids = [slot["person_id"] for slot in day["slots"]]
        assert len(ids) == 2
        assert len(set(ids)) == 2
    counts = {entry["id"]: entry["shifts"] for entry in roster["report"]["per_person"]}
    assert counts == {"a": 2, "b": 2}


def test_single_person_covers_every_slot_including_doubles():
    roster = build_roster(team("a"), "2026-12-07", "2026-12-07", slots_per_day=2)
    assert [slot["person_id"] for slot in roster["days"][0]["slots"]] == ["a", "a"]


def test_weekday_filter_limits_the_days():
    roster = build_roster(
        team("a", "b"), "2026-12-07", "2026-12-13", weekdays="mon,tue,wed,thu,fri"
    )
    assert len(roster["days"]) == 5
    assert roster["weekdays"] == ["mon", "tue", "wed", "thu", "fri"]
    assert roster["report"]["total_slots"] == 5
    assert all(day["weekday"] not in {"sat", "sun"} for day in roster["days"])


def test_empty_range_of_weekdays_yields_no_days():
    roster = build_roster(team("a"), "2026-12-12", "2026-12-13", weekdays="mon")
    assert roster["days"] == []
    assert roster["report"]["total_slots"] == 0
    assert roster["report"]["per_person"][0]["share"] == 0.0


def test_report_shares_add_up():
    roster = build_roster(team("a", "b", "c"), "2026-12-07", "2026-12-13")
    shares = [entry["share"] for entry in roster["report"]["per_person"]]
    assert pytest.approx(sum(shares), abs=0.2) == 100.0


def test_report_remaining_counts_down_from_the_cap():
    roster = build_roster(
        [{"id": "a", "name": "A", "max_shifts": 5}], "2026-12-07", "2026-12-08"
    )
    entry = roster["report"]["per_person"][0]
    assert (entry["shifts"], entry["remaining"], entry["max_shifts"]) == (2, 3, 5)


def test_assignments_mirror_the_day_entries():
    roster = build_roster(team("a", "b"), "2026-12-07", "2026-12-10", slots_per_day=2)
    flattened = [
        (day["day"], slot["slot"], slot["person_id"])
        for day in roster["days"]
        for slot in day["slots"]
        if slot["person_id"] is not None
    ]
    assert [(a["day"], a["slot"], a["person_id"]) for a in roster["assignments"]] == flattened


# -- request validation ----------------------------------------------------


def test_start_after_end_is_rejected():
    with pytest.raises(RotaError, match="on or before"):
        build_roster(team("a"), "2026-12-10", "2026-12-07")


def test_range_longer_than_the_cap_is_rejected():
    with pytest.raises(RotaError, match=str(MAX_SPAN_DAYS)):
        build_roster(team("a"), "2026-01-01", "2027-06-01")


@pytest.mark.parametrize("slots", [0, -1, "2", 1.0, True, MAX_SLOTS_PER_DAY + 1])
def test_bad_slots_per_day_is_rejected(slots):
    with pytest.raises(RotaError):
        build_roster(team("a"), "2026-12-07", "2026-12-08", slots_per_day=slots)


def test_bad_unavailable_date_is_rejected():
    with pytest.raises(RotaError):
        build_roster(
            [{"id": "a", "unavailable": ["9 December"]}], "2026-12-07", "2026-12-08"
        )
