"""Tests for geohash_kit: known vectors, round trips, neighbours and boxes."""

import math

import pytest

from geohash_kit import (
    BASE32,
    BBox,
    EARTH_RADIUS_KM,
    GeohashError,
    MAX_PRECISION,
    common_prefix,
    contains,
    cover_bbox,
    decode,
    decode_bbox,
    distance_km,
    encode,
    is_valid,
    neighbor,
    neighbors,
    normalise,
    precision_for_size,
    truncate,
)

# The two worked examples from the geohash literature.
KNOWN_VECTORS = [
    (42.6, -5.6, 5, "ezs42"),
    (57.64911, 10.40744, 11, "u4pruydqqvj"),
]

HASHES = ["ezs42", "u4pruydqqvj", "s0000", "tdr1v9", "9q8yy", "d", "ww8p1r4t8"]


# --------------------------------------------------------------------------
# encode
# --------------------------------------------------------------------------


@pytest.mark.parametrize("lat,lon,precision,expected", KNOWN_VECTORS)
def test_encode_known_vectors(lat, lon, precision, expected):
    assert encode(lat, lon, precision) == expected


def test_encode_default_precision_is_nine():
    assert len(encode(12.9716, 77.5946)) == 9


def test_encode_exact_values_for_known_points():
    assert encode(42.6, -5.6, 5) == "ezs42"
    assert encode(57.64911, 10.40744, 11) == "u4pruydqqvj"
    assert encode(12.9716, 77.5946, 6) == "tdr1v9"
    assert encode(0.0, 0.0, 1) == "s"


@pytest.mark.parametrize("precision", range(1, MAX_PRECISION + 1))
def test_round_trip_every_precision(precision):
    lat, lon = 28.6139, 77.2090
    gh = encode(lat, lon, precision)
    assert len(gh) == precision
    assert all(ch in BASE32 for ch in gh)
    assert encode(*decode(gh), precision) == gh
    assert contains(gh, lat, lon)
    assert decode(gh) == decode_bbox(gh).center


def test_longer_hash_extends_shorter_prefix():
    lat, lon = 19.0760, 72.8777
    full = encode(lat, lon, MAX_PRECISION)
    for precision in range(1, MAX_PRECISION + 1):
        assert full[:precision] == encode(lat, lon, precision)


@pytest.mark.parametrize(
    "lat,lon",
    [
        (90.0, 180.0),
        (-90.0, -180.0),
        (0.0, 0.0),
        (90.0, -180.0),
        (-90.0, 180.0),
        (-0.0, 0.0),
    ],
)
def test_encode_accepts_the_extremes(lat, lon):
    gh = encode(lat, lon, 6)
    assert is_valid(gh)
    assert contains(gh, lat, lon)


@pytest.mark.parametrize(
    "lat", [90.0001, -90.0001, 91, -91, float("nan"), float("inf"), float("-inf"), "12", None, True]
)
def test_encode_rejects_bad_latitude(lat):
    with pytest.raises(GeohashError):
        encode(lat, 0.0)


@pytest.mark.parametrize(
    "lon", [180.0001, -180.0001, 181, -181, float("nan"), float("inf"), "77", None, False]
)
def test_encode_rejects_bad_longitude(lon):
    with pytest.raises(GeohashError):
        encode(0.0, lon)


@pytest.mark.parametrize("precision", [0, -1, 13, 100, 1.5, "5", True, None, 5.0])
def test_encode_rejects_bad_precision(precision):
    with pytest.raises(GeohashError):
        encode(0.0, 0.0, precision)


# --------------------------------------------------------------------------
# decode / decode_bbox
# --------------------------------------------------------------------------


def test_decode_known_point_lands_in_the_right_cell():
    lat, lon = decode("u4pruydqqvj")
    assert abs(lat - 57.64911) < 1e-4
    assert abs(lon - 10.40744) < 1e-4


def test_decode_ezs42_centre_and_box():
    assert decode("ezs42") == (42.60498046875, -5.60302734375)
    box = decode_bbox("ezs42")
    assert box == BBox(42.5830078125, -5.625, 42.626953125, -5.5810546875)
    assert box.contains(42.6, -5.6)
    assert box.center == (42.60498046875, -5.60302734375)


def test_decode_bbox_is_centred_on_decode():
    for gh in HASHES:
        box = decode_bbox(gh)
        assert box.center == decode(gh)
        assert box.height_deg > 0 and box.width_deg > 0
        assert -90.0 <= box.min_lat < box.max_lat <= 90.0
        assert -180.0 <= box.min_lon < box.max_lon <= 180.0


def test_decode_is_case_insensitive_and_trims():
    assert decode("EZS42") == decode("ezs42")
    assert decode("  ezs42\n") == decode("ezs42")
    assert decode_bbox("EzS42") == decode_bbox("ezs42")


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "a", "i", "l", "o", "ezs4!", "ezs 42", "u4pruydqqvja", "A" * 13, None, 42, b"ezs42"],
)
def test_decode_rejects_invalid_geohashes(bad):
    with pytest.raises(GeohashError):
        decode(bad)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("ezs42", True),
        ("EZS42", True),
        ("u4pruydqqvj", True),
        ("0", True),
        ("z" * 12, True),
        ("", False),
        ("abc", False),
        ("ezs4a", False),
        ("ezs42 ", False),
        (" ezs42", False),
        ("z" * 13, False),
        ("ezs 42", False),
        (None, False),
        (123, False),
    ],
)
def test_is_valid(text, expected):
    assert is_valid(text) is expected


def test_normalise_returns_lowercase():
    assert normalise("  EZS42 ") == "ezs42"
    assert normalise("u4pruydqqvj") == "u4pruydqqvj"
    with pytest.raises(GeohashError):
        normalise("ezs4a")


# --------------------------------------------------------------------------
# BBox
# --------------------------------------------------------------------------


def test_bbox_properties():
    box = BBox(0.0, 10.0, 2.0, 14.0)
    assert box.center == (1.0, 12.0)
    assert box.height_deg == 2.0
    assert box.width_deg == 4.0


def test_bbox_contains_is_inclusive():
    box = BBox(0.0, 0.0, 1.0, 1.0)
    assert box.contains(0.5, 0.5)
    assert box.contains(0.0, 0.0)
    assert box.contains(1.0, 1.0)
    assert not box.contains(1.0001, 0.5)
    assert not box.contains(0.5, -0.0001)


def test_bbox_intersects():
    a = BBox(0.0, 0.0, 1.0, 1.0)
    assert a.intersects(BBox(0.5, 0.5, 1.5, 1.5))
    assert a.intersects(BBox(-1.0, -1.0, 0.5, 0.5))
    assert a.intersects(BBox(1.0, 0.0, 2.0, 1.0))  # shared edge counts
    assert not a.intersects(BBox(1.0001, 0.0, 2.0, 1.0))
    assert not a.intersects(BBox(0.0, 1.0001, 1.0, 2.0))


def test_contains_function_checks_the_cell():
    box = decode_bbox("ezs42")
    assert contains("ezs42", 42.6, -5.6)
    assert contains("ezs42", box.min_lat, box.min_lon)
    assert contains("ezs42", box.max_lat, box.max_lon)
    assert not contains("ezs42", box.max_lat + 1e-9, box.center[1])
    assert not contains("ezs42", box.center[0], box.min_lon - 1e-9)


# --------------------------------------------------------------------------
# neighbors
# --------------------------------------------------------------------------


@pytest.mark.parametrize("gh", HASHES)
def test_neighbors_are_eight_distinct_cells(gh):
    cells = neighbors(gh)
    assert list(cells) == ["n", "ne", "e", "se", "s", "sw", "w", "nw"]
    assert len(set(cells.values())) == 8
    assert gh not in cells.values()
    for cell in cells.values():
        assert len(cell) == len(gh)
        assert is_valid(cell)


@pytest.mark.parametrize("gh", HASHES)
def test_neighbor_geometry(gh):
    box = decode_bbox(gh)
    cells = neighbors(gh)
    north = decode_bbox(cells["n"])
    south = decode_bbox(cells["s"])
    east = decode_bbox(cells["e"])
    west = decode_bbox(cells["w"])
    northeast = decode_bbox(cells["ne"])

    # Shares an edge and keeps the same span.
    assert north.min_lat == pytest.approx(box.max_lat)
    assert north.min_lon == pytest.approx(box.min_lon)
    assert north.max_lon == pytest.approx(box.max_lon)
    assert south.max_lat == pytest.approx(box.min_lat)
    assert east.min_lon == pytest.approx(box.max_lon)
    assert east.min_lat == pytest.approx(box.min_lat)
    assert east.max_lat == pytest.approx(box.max_lat)
    assert west.max_lon == pytest.approx(box.min_lon)
    # Diagonal touches at the corner.
    assert northeast.min_lat == pytest.approx(box.max_lat)
    assert northeast.min_lon == pytest.approx(box.max_lon)


@pytest.mark.parametrize("gh", HASHES)
def test_neighbor_inverses_and_commutation(gh):
    assert neighbor(neighbor(gh, "n"), "s") == gh
    assert neighbor(neighbor(gh, "s"), "n") == gh
    assert neighbor(neighbor(gh, "e"), "w") == gh
    assert neighbor(neighbor(gh, "w"), "e") == gh
    assert neighbor(neighbor(gh, "ne"), "sw") == gh
    assert neighbor(neighbor(gh, "nw"), "se") == gh
    # North-then-east is the same cell as east-then-north.
    assert neighbor(neighbor(gh, "n"), "e") == neighbor(neighbor(gh, "e"), "n")
    assert neighbor(gh, "ne") == neighbor(neighbor(gh, "n"), "e")


def test_neighbor_direction_is_case_insensitive():
    assert neighbor("ezs42", "N") == neighbor("ezs42", "n")
    assert neighbor("ezs42", " sw ") == neighbor("ezs42", "sw")


@pytest.mark.parametrize("direction", ["", "north", "x", "nn", None, 1, ["n"]])
def test_neighbor_rejects_bad_direction(direction):
    with pytest.raises(GeohashError):
        neighbor("ezs42", direction)


def test_no_neighbor_past_the_poles():
    north_pole = encode(90.0, 10.0, 5)
    south_pole = encode(-90.0, 10.0, 5)
    assert neighbor(north_pole, "n") is None
    assert neighbor(north_pole, "ne") is None
    assert neighbor(north_pole, "nw") is None
    assert neighbor(south_pole, "s") is None
    assert neighbor(south_pole, "se") is None
    assert neighbor(south_pole, "sw") is None
    assert neighbor(north_pole, "s") is not None
    assert neighbor(south_pole, "n") is not None
    assert len(neighbors(north_pole)) == 5
    assert len(neighbors(south_pole)) == 5
    assert "n" not in neighbors(north_pole)
    assert "s" not in neighbors(south_pole)


def test_longitude_wraps_at_the_antimeridian():
    east_edge = encode(0.0, 180.0, 5)
    west_edge = encode(0.0, -180.0, 5)
    assert neighbor(east_edge, "e") == west_edge
    assert neighbor(west_edge, "w") == east_edge
    assert neighbor(east_edge, "ne") == neighbor(west_edge, "n")


def test_neighbor_works_at_max_precision():
    gh = encode(12.9716, 77.5946, MAX_PRECISION)
    north = neighbor(gh, "n")
    assert north is not None and len(north) == MAX_PRECISION
    assert neighbor(north, "s") == gh


# --------------------------------------------------------------------------
# prefixes and truncation
# --------------------------------------------------------------------------


def test_common_prefix():
    assert common_prefix("ezs42", "ezs48") == 4
    assert common_prefix("ezs42", "u4pru") == 0
    assert common_prefix("ezs42", "ezs42") == 5
    assert common_prefix("EZS42", "ezs48") == 4
    assert common_prefix("ezs42", "e") == 1


def test_truncate():
    assert truncate("u4pruydqqvj", 5) == "u4pru"
    assert truncate("u4pruydqqvj", 11) == "u4pruydqqvj"
    assert truncate("EZS42", 3) == "ezs"


@pytest.mark.parametrize("precision", [0, 12, -1, True, "3", None, 2.0])
def test_truncate_rejects_bad_precision(precision):
    with pytest.raises(GeohashError):
        truncate("u4pruydqqvj", precision)


# --------------------------------------------------------------------------
# cover_bbox
# --------------------------------------------------------------------------


def test_cover_bbox_of_a_point_is_one_cell():
    gh = encode(12.9716, 77.5946, 6)
    assert cover_bbox(12.9716, 77.5946, 12.9716, 77.5946, 6) == [gh]


def test_cover_bbox_of_two_by_two_cells_is_row_major():
    box = decode_bbox(encode(12.9716, 77.5946, 5))
    h = box.height_deg
    w = box.width_deg
    min_lat = box.min_lat
    min_lon = box.min_lon
    cells = cover_bbox(min_lat, min_lon, min_lat + 1.5 * h, min_lon + 1.5 * w, 5)

    assert len(cells) == 4
    assert len(set(cells)) == 4
    assert cells == [
        encode(min_lat + 0.5 * h, min_lon + 0.5 * w, 5),
        encode(min_lat + 0.5 * h, min_lon + 1.5 * w, 5),
        encode(min_lat + 1.5 * h, min_lon + 0.5 * w, 5),
        encode(min_lat + 1.5 * h, min_lon + 1.5 * w, 5),
    ]


@pytest.mark.parametrize("precision", [3, 5, 7])
def test_cover_bbox_contains_every_sampled_point(precision):
    min_lat, min_lon, max_lat, max_lon = 12.8, 77.4, 13.1, 77.8
    cells = set(cover_bbox(min_lat, min_lon, max_lat, max_lon, precision))
    assert cells
    for i in range(11):
        for j in range(11):
            lat = min_lat + (max_lat - min_lat) * i / 10
            lon = min_lon + (max_lon - min_lon) * j / 10
            assert encode(lat, lon, precision) in cells
    for cell in cells:
        assert is_valid(cell)
        assert len(cell) == precision


def test_cover_bbox_over_the_pole_and_antimeridian():
    cells = cover_bbox(89.0, 179.0, 90.0, 180.0, 3)
    assert cells
    assert encode(90.0, 180.0, 3) in cells
    assert encode(89.0, 179.0, 3) in cells
    assert all(is_valid(cell) for cell in cells)


def test_cover_bbox_rejects_inverted_or_bad_bounds():
    with pytest.raises(GeohashError):
        cover_bbox(13.0, 77.5, 12.9, 77.6)
    with pytest.raises(GeohashError):
        cover_bbox(12.9, 77.6, 13.0, 77.5)
    with pytest.raises(GeohashError):
        cover_bbox(-91.0, 0.0, 0.0, 1.0)
    with pytest.raises(GeohashError):
        cover_bbox(0.0, -181.0, 1.0, 1.0)
    with pytest.raises(GeohashError):
        cover_bbox(0.0, 0.0, 1.0, 1.0, 0)
    with pytest.raises(GeohashError):
        cover_bbox(0.0, 0.0, 1.0, 1.0, 13)


# --------------------------------------------------------------------------
# precision_for_size
# --------------------------------------------------------------------------


def test_precision_for_size_known_values():
    assert precision_for_size(6_000_000, lat=0.0) == 1
    assert precision_for_size(1_000, lat=0.0) == 7
    assert precision_for_size(1_000, lat=12.97) == 7
    assert precision_for_size(100, lat=12.97) == 8


@pytest.mark.parametrize("meters", [100_000, 10_000, 1_000, 100, 10])
def test_precision_for_size_is_the_smallest_fitting_precision(meters):
    lat = 12.97
    precision = precision_for_size(meters, lat=lat)
    box = decode_bbox(encode(lat, 77.59, precision))
    cos_lat = math.cos(math.radians(lat))
    assert box.height_deg * 111_320 <= meters
    assert box.width_deg * 111_320 * cos_lat <= meters
    if precision > 1:
        smaller = decode_bbox(encode(lat, 77.59, precision - 1))
        assert (
            smaller.height_deg * 111_320 > meters
            or smaller.width_deg * 111_320 * cos_lat > meters
        )


def test_precision_for_size_caps_at_max_precision():
    assert precision_for_size(1e-6, lat=0.0) == MAX_PRECISION
    assert precision_for_size(1e-6, lat=0.0, max_precision=8) == 8


@pytest.mark.parametrize("meters", [0, -1, float("nan"), float("inf"), "100", None, True])
def test_precision_for_size_rejects_bad_size(meters):
    with pytest.raises(GeohashError):
        precision_for_size(meters)


def test_precision_for_size_rejects_bad_lat_and_precision():
    with pytest.raises(GeohashError):
        precision_for_size(100, lat=91)
    with pytest.raises(GeohashError):
        precision_for_size(100, max_precision=0)
    with pytest.raises(GeohashError):
        precision_for_size(100, max_precision=13)


# --------------------------------------------------------------------------
# distance_km
# --------------------------------------------------------------------------


def test_distance_degree_along_equator_and_meridian():
    expected = EARTH_RADIUS_KM * math.radians(1.0)
    assert distance_km(0.0, 0.0, 0.0, 1.0) == pytest.approx(expected, rel=1e-9)
    assert distance_km(0.0, 0.0, 1.0, 0.0) == pytest.approx(expected, rel=1e-9)


def test_distance_known_city_pairs():
    # Bengaluru to Chennai, and Delhi to Mumbai (great-circle).
    assert distance_km(12.9716, 77.5946, 13.0827, 80.2707) == pytest.approx(290.17, abs=1.0)
    assert distance_km(28.6139, 77.2090, 19.0760, 72.8777) == pytest.approx(1148.10, abs=1.0)


def test_distance_is_zero_and_symmetric():
    assert distance_km(12.9716, 77.5946, 12.9716, 77.5946) == 0.0
    a = distance_km(28.6139, 77.2090, 19.0760, 72.8777)
    b = distance_km(19.0760, 72.8777, 28.6139, 77.2090)
    assert a == pytest.approx(b, rel=1e-12)


def test_distance_rejects_bad_coordinates():
    with pytest.raises(GeohashError):
        distance_km(91.0, 0.0, 0.0, 0.0)
    with pytest.raises(GeohashError):
        distance_km(0.0, 181.0, 0.0, 0.0)
    with pytest.raises(GeohashError):
        distance_km(0.0, 0.0, float("nan"), 0.0)
