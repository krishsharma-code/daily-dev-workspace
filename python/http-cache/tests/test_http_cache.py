"""Tests for http_cache: parsing, age, freshness, validators and Vary."""

from datetime import datetime, timedelta, timezone

import pytest

from http_cache import (
    CacheStatus,
    conditional_request_headers,
    etag_matches,
    evaluate,
    format_http_date,
    merge_not_modified,
    needs_validation,
    parse_cache_control,
    parse_etag,
    parse_http_date,
    parse_vary,
    vary_key,
    vary_matches,
)

T0 = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def http_date(seconds: float) -> str:
    return format_http_date(at(seconds))


# --------------------------------------------------------- cache-control


def test_parse_cache_control_basic_and_case():
    parsed = parse_cache_control("Max-Age=60, No-Cache, MUST-REVALIDATE")
    assert parsed == {"max-age": "60", "no-cache": None, "must-revalidate": None}


def test_parse_cache_control_strips_quotes_and_keeps_inner_commas():
    parsed = parse_cache_control('private="set-cookie, x-trace", max-age=30')
    assert parsed["private"] == "set-cookie, x-trace"
    assert parsed["max-age"] == "30"


def test_parse_cache_control_duplicates_keep_first():
    assert parse_cache_control("max-age=10, max-age=99")["max-age"] == "10"


def test_parse_cache_control_empty():
    assert parse_cache_control(None) == {}
    assert parse_cache_control("") == {}


# ------------------------------------------------------------- http dates


def test_parse_http_date_all_three_formats_agree():
    expected = datetime(1994, 11, 6, 8, 49, 37, tzinfo=timezone.utc)
    for value in (
        "Sun, 06 Nov 1994 08:49:37 GMT",
        "Sunday, 06-Nov-94 08:49:37 GMT",
        "Sun Nov  6 08:49:37 1994",
    ):
        assert parse_http_date(value) == expected


def test_parse_http_date_rejects_garbage_without_raising():
    assert parse_http_date("not a date") is None
    assert parse_http_date(None) is None
    assert parse_http_date("") is None


def test_format_http_date_roundtrip():
    text = format_http_date(T0)
    assert text == "Sat, 19 Dec 2026 12:00:00 GMT"
    assert parse_http_date(text) == T0
    assert format_http_date(T0.timestamp()) == text


# ------------------------------------------------------------------- etag


def test_parse_etag_strong_and_weak():
    assert parse_etag('"abc"') == (False, "abc")
    assert parse_etag('W/"abc"') == (True, "abc")
    assert parse_etag('w/"abc"') == (True, "abc")
    assert parse_etag("abc") is None
    assert parse_etag('"a"b"') is None
    assert parse_etag(None) is None


def test_etag_weak_comparison_ignores_prefix():
    assert etag_matches('W/"abc"', '"abc"')
    assert etag_matches('"abc"', 'W/"abc"')
    assert etag_matches('"abc"', '"abc"')
    assert not etag_matches('"abc"', '"abd"')


def test_etag_matches_list_star_and_missing():
    assert etag_matches('"x", "abc", "y"', '"abc"')
    assert etag_matches("*", '"abc"')
    assert not etag_matches("*", None)
    assert not etag_matches(None, '"abc"')
    assert not etag_matches('"x", "y"', '"abc"')


def test_etag_list_split_ignores_commas_inside_quotes():
    assert etag_matches('"a,b", "c"', '"a,b"')
    assert not etag_matches('"a,b", "c"', '"b"')


def test_conditional_request_headers_prefers_both_validators():
    headers = {
        "ETag": 'W/"v7"',
        "Last-Modified": "Sat, 19 Dec 2026 11:00:00 GMT",
    }
    built = conditional_request_headers(headers)
    assert built == {
        "If-None-Match": 'W/"v7"',
        "If-Modified-Since": "Sat, 19 Dec 2026 11:00:00 GMT",
    }


def test_conditional_request_headers_skips_corrupt_etag():
    built = conditional_request_headers({"ETag": "v7", "Last-Modified": "junk"})
    assert built == {}


def test_merge_not_modified_updates_but_never_body_fields():
    stored = {
        "Cache-Control": "max-age=10",
        "Content-Length": "1200",
        "ETag": '"v1"',
    }
    fresh = {
        "Cache-Control": "max-age=600",
        "Content-Length": "9",
        "Content-Encoding": "br",
        "Date": "Sat, 19 Dec 2026 12:00:00 GMT",
        "Age": "0",
    }
    merged = merge_not_modified(stored, fresh)
    assert merged["cache-control"] == "max-age=600"
    assert merged["content-length"] == "1200"
    assert "content-encoding" not in merged
    assert merged["etag"] == '"v1"'
    assert merged["age"] == "0"


# ------------------------------------------------------------------- vary


def test_parse_vary_lowercases_dedupes_and_keeps_order():
    assert parse_vary("Accept, accept-encoding, Accept") == ("accept", "accept-encoding")
    assert parse_vary(None) == ()
    assert parse_vary("*") == ("*",)


def test_vary_key_missing_and_empty_are_equal():
    key = vary_key(("accept-encoding", "accept"), {"Accept-Encoding": "  "})
    assert key == (("accept-encoding", None), ("accept", None))


def test_vary_matches_requires_same_selection():
    assert vary_matches("Accept-Encoding", {"Accept-Encoding": "gzip"}, {"accept-encoding": "gzip"})
    assert not vary_matches("Accept-Encoding", {"Accept-Encoding": "br"}, {"Accept-Encoding": "gzip"})
    assert not vary_matches("Accept-Encoding", {"Accept-Encoding": "gzip"}, {})


def test_vary_star_never_matches_and_absent_always_matches():
    assert not vary_matches("*", {"Accept": "a"}, {"Accept": "a"})
    assert vary_matches(None, {}, {})


# ------------------------------------------------------- age & freshness


def test_max_age_fresh_then_stale():
    headers = {"Cache-Control": "max-age=60"}
    fresh = evaluate(headers, now=T0, stored_at=T0)
    assert fresh.cacheable and fresh.fresh
    assert fresh.freshness_lifetime == 60
    assert fresh.lifetime_source == "max-age"
    assert fresh.remaining == 60

    stale = evaluate(headers, now=at(61), stored_at=T0)
    assert stale.cacheable and not stale.fresh
    assert stale.stale_for == pytest.approx(1.0)
    assert needs_validation(stale)


def test_age_header_counts_towards_current_age():
    headers = {"Cache-Control": "max-age=100", "Age": "90"}
    status = evaluate(headers, now=T0, stored_at=T0)
    assert status.age == pytest.approx(90.0)
    assert status.fresh

    later = evaluate(headers, now=at(15), stored_at=T0)
    assert later.age == pytest.approx(105.0)
    assert not later.fresh


def test_date_header_supplies_apparent_age():
    headers = {
        "Cache-Control": "max-age=60",
        "Date": http_date(-300),
    }
    status = evaluate(headers, now=T0, stored_at=T0)
    assert status.age == pytest.approx(300.0)
    assert not status.fresh


def test_request_time_sharpens_age():
    headers = {"Cache-Control": "max-age=100", "Age": "10"}
    status = evaluate(headers, now=T0, stored_at=T0, request_time=at(-5))
    assert status.age == pytest.approx(15.0)


def test_expires_is_relative_to_date():
    headers = {
        "Date": http_date(0),
        "Expires": http_date(120),
    }
    status = evaluate(headers, now=at(60), stored_at=T0)
    assert status.lifetime_source == "expires"
    assert status.freshness_lifetime == pytest.approx(120.0)
    assert status.fresh


def test_expires_in_the_past_is_immediately_stale():
    status = evaluate({"Date": http_date(0), "Expires": http_date(-10)}, now=T0, stored_at=T0)
    assert status.freshness_lifetime == 0
    assert not status.fresh


def test_heuristic_lifetime_from_last_modified():
    headers = {"Date": http_date(0), "Last-Modified": http_date(-1000)}
    status = evaluate(headers, now=T0, stored_at=T0)
    assert status.lifetime_source == "heuristic"
    assert status.freshness_lifetime == pytest.approx(100.0)

    disabled = evaluate(headers, now=T0, stored_at=T0, heuristic_fraction=0)
    assert disabled.freshness_lifetime == 0
    assert not disabled.fresh


def test_heuristic_lifetime_is_capped():
    headers = {"Date": http_date(0), "Last-Modified": http_date(-10_000_000)}
    status = evaluate(headers, now=T0, stored_at=T0, heuristic_cap=600)
    assert status.freshness_lifetime == pytest.approx(600.0)


def test_invalid_max_age_is_treated_as_zero():
    status = evaluate({"Cache-Control": "max-age=abc"}, now=T0, stored_at=T0)
    assert status.freshness_lifetime == 0
    assert not status.fresh


def test_no_cache_forces_validation_even_when_fresh():
    status = evaluate({"Cache-Control": "no-cache, max-age=600"}, now=T0, stored_at=T0)
    assert status.no_cache
    assert not status.fresh
    assert needs_validation(status)


# ----------------------------------------------------------- cacheability


def test_no_store_is_not_cacheable():
    status = evaluate({"Cache-Control": "no-store, max-age=600"}, now=T0, stored_at=T0)
    assert not status.cacheable
    assert status.reason == "no-store"


def test_private_only_blocks_shared_caches():
    headers = {"Cache-Control": "private, max-age=60"}
    assert evaluate(headers, now=T0, stored_at=T0).cacheable
    shared = evaluate(headers, now=T0, stored_at=T0, shared=True)
    assert not shared.cacheable
    assert "private" in shared.reason


def test_s_maxage_only_applies_to_shared_caches():
    headers = {"Cache-Control": "max-age=10, s-maxage=600"}
    private = evaluate(headers, now=at(60), stored_at=T0)
    shared = evaluate(headers, now=at(60), stored_at=T0, shared=True)
    assert not private.fresh
    assert shared.fresh
    assert shared.lifetime_source == "s-maxage"


def test_authorization_blocks_shared_cache_without_public():
    headers = {"Cache-Control": "max-age=60"}
    request = {"Authorization": "Bearer token"}
    assert evaluate(headers, request_headers=request, now=T0, stored_at=T0).cacheable
    assert not evaluate(headers, request_headers=request, now=T0, stored_at=T0, shared=True).cacheable

    for rescue in ("public, max-age=60", "s-maxage=60", "must-revalidate, max-age=60"):
        status = evaluate(
            {"Cache-Control": rescue}, request_headers=request, now=T0, stored_at=T0, shared=True
        )
        assert status.cacheable, rescue


def test_post_is_not_cacheable_by_default():
    status = evaluate({"Cache-Control": "max-age=60"}, method="POST", now=T0, stored_at=T0)
    assert not status.cacheable
    assert "POST" in status.reason


def test_uncacheable_status_needs_explicit_freshness():
    assert not evaluate({}, status=206, now=T0, stored_at=T0).cacheable
    assert evaluate({"Cache-Control": "max-age=60"}, status=206, now=T0, stored_at=T0).cacheable
    assert evaluate({}, status=404, now=T0, stored_at=T0).cacheable


def test_immutable_must_revalidate_and_stale_extensions_are_reported():
    status = evaluate(
        {
            "Cache-Control": "max-age=60, immutable, must-revalidate, "
            "stale-while-revalidate=30, stale-if-error=120",
            "ETag": '"v1"',
            "Vary": "Accept-Encoding",
        },
        now=T0,
        stored_at=T0,
    )
    assert status.immutable and status.must_revalidate
    assert status.stale_while_revalidate == 30
    assert status.stale_if_error == 120
    assert status.vary == ("accept-encoding",)
    assert status.revalidatable


def test_status_without_validators_is_not_revalidatable():
    status = evaluate({"Cache-Control": "max-age=0"}, now=T0, stored_at=T0)
    assert isinstance(status, CacheStatus)
    assert not status.revalidatable


def test_stored_at_defaults_to_now_so_age_is_zero():
    status = evaluate({"Cache-Control": "max-age=5"}, now=T0)
    assert status.age == pytest.approx(0.0)
    assert status.fresh
