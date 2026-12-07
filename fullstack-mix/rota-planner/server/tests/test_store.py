"""Tests for the SQLite store: people, days away and roster hand-off."""

import sqlite3

import pytest

from rota import RotaError
from store import Conflict, NotFound, RotaStore, StoreError


@pytest.fixture()
def store():
    with RotaStore(":memory:") as rota_store:
        yield rota_store


def test_new_store_is_empty(store):
    assert store.list_people() == []


def test_add_person_returns_a_slugged_payload(store):
    person = store.add_person("  Asha   Rao ", max_shifts=3)
    assert person["id"] == "asha-rao"
    assert person["name"] == "Asha Rao"
    assert person["max_shifts"] == 3
    assert person["unavailable"] == []
    assert person["created_at"].startswith("20")


def test_names_are_unique_ignoring_case_and_spacing(store):
    store.add_person("Asha Rao")
    with pytest.raises(Conflict):
        store.add_person("  asha   rao ")


def test_similar_names_get_distinct_ids(store):
    first = store.add_person("Asha R")
    second = store.add_person("Asha-R")
    assert first["id"] == "asha-r"
    assert second["id"] == "asha-r-2"


def test_people_keep_insertion_order(store):
    for name in ["Chitra", "Asha", "Bharat"]:
        store.add_person(name)
    assert [p["name"] for p in store.list_people()] == ["Chitra", "Asha", "Bharat"]


@pytest.mark.parametrize("name", ["", "   ", None, 42])
def test_names_are_validated(store, name):
    with pytest.raises(StoreError):
        store.add_person(name)


def test_name_length_is_capped(store):
    with pytest.raises(StoreError, match="characters or less"):
        store.add_person("x" * 81)


def test_max_shifts_is_validated(store):
    with pytest.raises(RotaError):
        store.add_person("Asha", max_shifts=-2)


def test_get_person_404s_for_unknown_ids(store):
    with pytest.raises(NotFound):
        store.get_person("nobody")


def test_delete_person_removes_them_and_their_days(store):
    person = store.add_person("Asha")
    store.add_unavailable(person["id"], "2026-12-09")

    deleted = store.delete_person(person["id"])
    assert deleted["id"] == "asha"
    assert store.list_people() == []
    with pytest.raises(NotFound):
        store.get_person("asha")

    rows = store.conn.execute("SELECT COUNT(*) AS n FROM unavailability").fetchone()
    assert rows["n"] == 0


def test_adding_the_same_day_twice_is_idempotent(store):
    person = store.add_person("Asha")
    first = store.add_unavailable(person["id"], "2026-12-09")
    second = store.add_unavailable(person["id"], "2026-12-09")

    assert first["created"] is True
    assert second["created"] is False
    assert second["person"]["unavailable"] == ["2026-12-09"]


def test_unavailable_days_are_sorted(store):
    person = store.add_person("Asha")
    for day in ["2026-12-11", "2026-12-09"]:
        store.add_unavailable(person["id"], day)
    assert store.get_person(person["id"])["unavailable"] == ["2026-12-09", "2026-12-11"]


def test_removing_a_day_reports_whether_it_existed(store):
    person = store.add_person("Asha")
    store.add_unavailable(person["id"], "2026-12-09")

    assert store.remove_unavailable(person["id"], "2026-12-09")["removed"] is True
    assert store.remove_unavailable(person["id"], "2026-12-09")["removed"] is False


def test_bad_day_is_rejected(store):
    person = store.add_person("Asha")
    with pytest.raises(RotaError):
        store.add_unavailable(person["id"], "next Tuesday")


def test_unavailable_for_unknown_person_404s(store):
    with pytest.raises(NotFound):
        store.add_unavailable("ghost", "2026-12-09")


def test_roster_needs_a_team(store):
    with pytest.raises(RotaError, match="at least one person"):
        store.roster("2026-12-07", "2026-12-13")


def test_roster_uses_stored_people_and_their_days_away(store):
    asha = store.add_person("Asha")
    bharat = store.add_person("Bharat")
    store.add_unavailable(asha["id"], "2026-12-07")

    roster = store.roster("2026-12-07", "2026-12-08")
    assert roster["days"][0]["slots"][0]["person_id"] == bharat["id"]
    assert roster["report"]["filled"] == 2


def test_roster_respects_stored_caps(store):
    store.add_person("Asha", max_shifts=1)
    store.add_person("Bharat", max_shifts=1)

    roster = store.roster("2026-12-07", "2026-12-10")
    assert roster["report"]["unfilled"] == 2


def test_store_persists_across_reopens(tmp_path):
    path = str(tmp_path / "rota.db")
    with RotaStore(path) as first:
        first.add_person("Asha", max_shifts=2)

    with RotaStore(path) as second:
        people = second.list_people()
        assert len(people) == 1
        assert people[0]["max_shifts"] == 2


def test_foreign_keys_are_enforced(store):
    with pytest.raises(sqlite3.IntegrityError):
        store.conn.execute(
            "INSERT INTO unavailability (person_id, day) VALUES ('ghost', '2026-12-09')"
        )
