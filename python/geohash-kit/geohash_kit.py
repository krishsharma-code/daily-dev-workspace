"""Geohash encoding, decoding and grid navigation — standard library only.

A geohash maps a (latitude, longitude) pair to a short base-32 string. Every
character narrows the rectangle by a factor of 32, and two points that share
a prefix lie in the same rectangle — so a geohash doubles as a proximity key
("this cell or one of its eight neighbours") and as an index-friendly way to
query a bounding box.

    from geohash_kit import encode, decode, neighbors, cover_bbox

    encode(12.9716, 77.5946, 6)            # 'tdr1v9'  (Bengaluru)
    decode('ezs42')                        # (42.60498046875, -5.60302734375)
    neighbors('ezs42')['n']                # cell directly to the north
    cover_bbox(12.9, 77.5, 13.0, 77.7, 5)  # every precision-5 cell touching the box

Design notes
------------
* The alphabet is the geohash base 32 (``0123456789bcdefghjkmnpqrstuvwxyz``)
  — no ``a``, ``i``, ``l`` or ``o`` — and input is accepted in either case.
* Latitude is limited to [-90, 90] and longitude to [-180, 180]. Longitude
  wraps around the antimeridian for neighbours; latitude does not, so a cell
  on the pole has no neighbour in that direction (``None``).
* Cells are closed boxes: a point on a shared edge belongs to the cell on the
  higher side, and the eastern edge of the right-most cell is 180, not -180.
* Neighbours are derived from the cell geometry rather than lookup tables, so
  they are exact at every precision from 1 to 12.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = [
    "BASE32",
    "BBox",
    "EARTH_RADIUS_KM",
    "GeohashError",
    "MAX_PRECISION",
    "common_prefix",
    "contains",
    "cover_bbox",
    "decode",
    "decode_bbox",
    "distance_km",
    "encode",
    "is_valid",
    "neighbor",
    "neighbors",
    "normalise",
    "precision_for_size",
    "truncate",
]

#: Geohash base-32 alphabet, in value order (no a, i, l, o).
BASE32 = "0123456789bcdefghjkmnpqrstuvwxyz"
_INDEX = {ch: i for i, ch in enumerate(BASE32)}

#: Longest geohash this module will read or write.
MAX_PRECISION = 12

#: Mean Earth radius in kilometres (IUGG), used by :func:`distance_km`.
EARTH_RADIUS_KM = 6371.0088

#: Rough metres per degree of latitude, used for size estimates.
_METRES_PER_DEGREE = 111_320.0

#: Canonical order used by :func:`neighbors`.
_NEIGHBOR_ORDER = ("n", "ne", "e", "se", "s", "sw", "w", "nw")
_DIRECTION_DELTA = {
    "n": (1, 0),
    "ne": (1, 1),
    "e": (0, 1),
    "se": (-1, 1),
    "s": (-1, 0),
    "sw": (-1, -1),
    "w": (0, -1),
    "nw": (1, -1),
}


class GeohashError(ValueError):
    """Raised for an invalid coordinate, precision, direction or geohash."""


@dataclass(frozen=True)
class BBox:
    """A latitude/longitude rectangle, closed on every edge."""

    min_lat: float
    min_lon: float
    max_lat: float
    max_lon: float

    @property
    def center(self) -> tuple[float, float]:
        """``(lat, lon)`` of the rectangle's midpoint."""
        return ((self.min_lat + self.max_lat) / 2.0, (self.min_lon + self.max_lon) / 2.0)

    @property
    def height_deg(self) -> float:
        """North-south span in degrees."""
        return self.max_lat - self.min_lat

    @property
    def width_deg(self) -> float:
        """East-west span in degrees."""
        return self.max_lon - self.min_lon

    def contains(self, lat: float, lon: float) -> bool:
        """True when the point lies inside or on the edge of the box."""
        return self.min_lat <= lat <= self.max_lat and self.min_lon <= lon <= self.max_lon

    def intersects(self, other: "BBox") -> bool:
        """True when the two boxes share at least one point (edges count)."""
        return (
            self.min_lat <= other.max_lat
            and other.min_lat <= self.max_lat
            and self.min_lon <= other.max_lon
            and other.min_lon <= self.max_lon
        )


def _number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GeohashError(f"{name} must be a number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise GeohashError(f"{name} must be finite")
    return number


def _check_lat(lat) -> float:
    lat = _number(lat, "latitude")
    if not -90.0 <= lat <= 90.0:
        raise GeohashError(f"latitude {lat} is outside [-90, 90]")
    return lat


def _check_lon(lon) -> float:
    lon = _number(lon, "longitude")
    if not -180.0 <= lon <= 180.0:
        raise GeohashError(f"longitude {lon} is outside [-180, 180]")
    return lon


def _check_precision(precision, limit: int = MAX_PRECISION) -> int:
    if isinstance(precision, bool) or not isinstance(precision, int):
        raise GeohashError("precision must be an integer")
    if not 1 <= precision <= limit:
        raise GeohashError(f"precision must be between 1 and {limit}, got {precision}")
    return precision


def normalise(geohash) -> str:
    """Return the canonical lower-case geohash, trimming outer whitespace.

    Raises :class:`GeohashError` for a non-string, an empty string, a string
    longer than :data:`MAX_PRECISION`, or a character outside the alphabet.
    """
    if not isinstance(geohash, str):
        raise GeohashError("geohash must be a string")
    text = geohash.strip().lower()
    if not text:
        raise GeohashError("geohash is empty")
    if len(text) > MAX_PRECISION:
        raise GeohashError(f"geohash is longer than {MAX_PRECISION} characters")
    for ch in text:
        if ch not in _INDEX:
            raise GeohashError(f"invalid geohash character {ch!r}")
    return text


def is_valid(geohash) -> bool:
    """True when ``geohash`` is a well-formed 1..12 character geohash.

    Case-insensitive, but strict about everything else: no whitespace, no
    characters outside the base-32 alphabet.
    """
    if not isinstance(geohash, str) or not 1 <= len(geohash) <= MAX_PRECISION:
        return False
    return all(ch in _INDEX for ch in geohash.lower())


def encode(lat, lon, precision: int = 9) -> str:
    """Encode a coordinate as a geohash of ``precision`` characters.

    ``lat`` must be in [-90, 90], ``lon`` in [-180, 180] and ``precision``
    an integer from 1 to :data:`MAX_PRECISION`. Points on a cell boundary go
    to the cell on the higher side (north / east).
    """
    lat = _check_lat(lat)
    lon = _check_lon(lon)
    precision = _check_precision(precision)

    lat_lo, lat_hi = -90.0, 90.0
    lon_lo, lon_hi = -180.0, 180.0
    chars: list[str] = []
    bits = 0
    value = 0
    take_lon = True

    while len(chars) < precision:
        if take_lon:
            mid = (lon_lo + lon_hi) / 2.0
            if lon >= mid:
                value = (value << 1) | 1
                lon_lo = mid
            else:
                value <<= 1
                lon_hi = mid
        else:
            mid = (lat_lo + lat_hi) / 2.0
            if lat >= mid:
                value = (value << 1) | 1
                lat_lo = mid
            else:
                value <<= 1
                lat_hi = mid
        take_lon = not take_lon
        bits += 1
        if bits == 5:
            chars.append(BASE32[value])
            value = 0
            bits = 0
    return "".join(chars)


def decode_bbox(geohash) -> BBox:
    """Return the rectangle a geohash stands for."""
    gh = normalise(geohash)
    lat_lo, lat_hi = -90.0, 90.0
    lon_lo, lon_hi = -180.0, 180.0
    take_lon = True

    for ch in gh:
        value = _INDEX[ch]
        for mask in (16, 8, 4, 2, 1):
            if take_lon:
                mid = (lon_lo + lon_hi) / 2.0
                if value & mask:
                    lon_lo = mid
                else:
                    lon_hi = mid
            else:
                mid = (lat_lo + lat_hi) / 2.0
                if value & mask:
                    lat_lo = mid
                else:
                    lat_hi = mid
            take_lon = not take_lon
    return BBox(min_lat=lat_lo, min_lon=lon_lo, max_lat=lat_hi, max_lon=lon_hi)


def decode(geohash) -> tuple[float, float]:
    """Return the ``(lat, lon)`` of the centre of a geohash cell."""
    return decode_bbox(geohash).center


def contains(geohash, lat, lon) -> bool:
    """True when the coordinate falls inside (or on the edge of) the cell."""
    return decode_bbox(geohash).contains(_check_lat(lat), _check_lon(lon))


def neighbor(geohash, direction: str) -> str | None:
    """Return the neighbouring cell in ``direction``, or ``None`` past a pole.

    ``direction`` is one of ``n``, ``s``, ``e``, ``w``, ``ne``, ``nw``, ``se``,
    ``sw`` (case-insensitive). The neighbour has the same precision. Moving
    east/west past ±180 wraps to the other side of the map; moving north or
    south past a pole has no cell, so ``None`` is returned.
    """
    gh = normalise(geohash)
    if not isinstance(direction, str):
        raise GeohashError("direction must be a string")
    key = direction.strip().lower()
    if key not in _DIRECTION_DELTA:
        raise GeohashError(
            f"unknown direction {direction!r}; use one of "
            + ", ".join(_NEIGHBOR_ORDER)
        )
    dlat, dlon = _DIRECTION_DELTA[key]
    box = decode_bbox(gh)
    lat = box.center[0] + dlat * box.height_deg
    if lat > 90.0 or lat < -90.0:
        return None
    lon = box.center[1] + dlon * box.width_deg
    if lon > 180.0:
        lon -= 360.0
    elif lon < -180.0:
        lon += 360.0
    return encode(lat, lon, len(gh))


def neighbors(geohash) -> dict[str, str]:
    """The adjacent cells that exist, keyed by direction.

    Keys are returned in the order ``n, ne, e, se, s, sw, w, nw``; directions
    that leave the map (across a pole) are omitted.
    """
    result: dict[str, str] = {}
    for key in _NEIGHBOR_ORDER:
        cell = neighbor(geohash, key)
        if cell is not None:
            result[key] = cell
    return result


def common_prefix(a, b) -> int:
    """Number of leading geohash characters the two cells share."""
    first = normalise(a)
    second = normalise(b)
    length = 0
    for x, y in zip(first, second):
        if x != y:
            break
        length += 1
    return length


def truncate(geohash, precision: int) -> str:
    """The ancestor cell of ``geohash`` at ``precision`` characters."""
    gh = normalise(geohash)
    _check_precision(precision, limit=len(gh))
    return gh[:precision]


def cover_bbox(
    min_lat, min_lon, max_lat, max_lon, precision: int = 5
) -> list[str]:
    """Every geohash cell at ``precision`` that touches the bounding box.

    Cells are returned in row-major order: south to north, and west to east
    within each row. A cell counts when its rectangle intersects the box,
    including a shared edge.
    """
    min_lat = _check_lat(min_lat)
    max_lat = _check_lat(max_lat)
    min_lon = _check_lon(min_lon)
    max_lon = _check_lon(max_lon)
    precision = _check_precision(precision)
    if min_lat > max_lat:
        raise GeohashError("min_lat is greater than max_lat")
    if min_lon > max_lon:
        raise GeohashError("min_lon is greater than max_lon")

    corner = decode_bbox(encode(min_lat, min_lon, precision))
    lat_step = corner.height_deg
    lon_step = corner.width_deg

    lats: list[float] = []
    lat = corner.min_lat + lat_step / 2.0
    while lat <= 90.0 and lat - lat_step / 2.0 <= max_lat + 1e-9:
        lats.append(lat)
        lat += lat_step

    lons: list[float] = []
    lon = corner.min_lon + lon_step / 2.0
    while lon <= 180.0 and lon - lon_step / 2.0 <= max_lon + 1e-9:
        lons.append(lon)
        lon += lon_step

    return [encode(lat, lon, precision) for lat in lats for lon in lons]


def precision_for_size(meters, lat: float = 0.0, max_precision: int = MAX_PRECISION) -> int:
    """Smallest precision whose cell is no wider or taller than ``meters``.

    Cell width shrinks with latitude, so pass the latitude of the area you
    care about. Sizes are approximate (a degree of latitude is taken as
    111.32 km and a degree of longitude as that times cos(latitude)). If no
    precision up to ``max_precision`` is small enough, ``max_precision`` is
    returned.
    """
    meters = _number(meters, "meters")
    if meters <= 0:
        raise GeohashError("meters must be greater than 0")
    lat = _check_lat(lat)
    max_precision = _check_precision(max_precision)
    cos_lat = math.cos(math.radians(lat))
    for precision in range(1, max_precision + 1):
        box = decode_bbox(encode(lat, 0.0, precision))
        height_m = box.height_deg * _METRES_PER_DEGREE
        width_m = box.width_deg * _METRES_PER_DEGREE * cos_lat
        if height_m <= meters and width_m <= meters:
            return precision
    return max_precision


def distance_km(lat1, lon1, lat2, lon2) -> float:
    """Great-circle (haversine) distance between two points, in kilometres."""
    lat1 = _check_lat(lat1)
    lon1 = _check_lon(lon1)
    lat2 = _check_lat(lat2)
    lon2 = _check_lon(lon2)

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))
