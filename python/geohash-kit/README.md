# geohash-kit

Geohash encoding, decoding and grid navigation — standard library only, no
dependencies.

A geohash turns a latitude and longitude into a short base-32 string in which
every shared prefix is a shared rectangle. That makes it a compact proximity
key: cells that touch the same point share a prefix, and the eight neighbours
of a cell are one call away.

```python
from geohash_kit import encode, decode, neighbors, cover_bbox

encode(42.6, -5.6, 5)          # 'ezs42'
encode(57.64911, 10.40744, 11) # 'u4pruydqqvj'
encode(12.9716, 77.5946, 6)    # 'tdr1v9'  (Bengaluru)

decode('ezs42')                # (42.60498046875, -5.60302734375)
decode_bbox('ezs42')           # BBox(42.5830078125, -5.625, 42.626953125, -5.5810546875)

neighbors('ezs42')['n']        # 'ezs48'
neighbor('ezs42', 'sw')        # 'ezefp'

cover_bbox(12.9, 77.5, 13.0, 77.7, 5)   # 18 precision-5 cells, south to north
```

## Why use this

A nearby search is usually "give me everything within a few kilometres". With
geohashes that becomes an index-friendly query: encode the centre, ask for the
cell and its eight neighbours (`neighbors`), and only compute exact distances
on the shortlist (`distance_km`). The same prefix trick works for caching and
partitioning — `common_prefix` and `truncate` tell you how much two cells
share and how to roll a precise hash up to a coarser one.

The module is small on purpose: encoding, decoding, navigation, bounding-box
covering, and a few sizing helpers. Nothing here does I/O, stores data or
depends on a database.

## API

| Name | Purpose |
| --- | --- |
| `encode(lat, lon, precision=9)` | Geohash string for a coordinate, 1–12 characters. |
| `decode(geohash)` | `(lat, lon)` of the centre of the cell. |
| `decode_bbox(geohash)` | The cell's `BBox(min_lat, min_lon, max_lat, max_lon)`. |
| `contains(geohash, lat, lon)` | True when the point lies inside (or on the edge of) the cell. |
| `neighbor(geohash, direction)` | Adjacent cell in `n`, `ne`, `e`, `se`, `s`, `sw`, `w` or `nw`; `None` past a pole. |
| `neighbors(geohash)` | Dict of the adjacent cells that exist, in that same order. |
| `common_prefix(a, b)` | Number of leading characters two hashes share. |
| `truncate(geohash, precision)` | The ancestor cell at `precision` characters. |
| `cover_bbox(min_lat, min_lon, max_lat, max_lon, precision=5)` | Every cell at `precision` that touches the box, row-major (south → north, west → east). |
| `precision_for_size(meters, lat=0.0, max_precision=12)` | Smallest precision whose cell is no wider or taller than `meters`. |
| `distance_km(lat1, lon1, lat2, lon2)` | Haversine great-circle distance in kilometres. |
| `normalise(geohash)` | Lower-case, trimmed geohash; raises on invalid input. |
| `is_valid(geohash)` | True for a well-formed 1–12 character geohash (either case). |
| `BBox` | Frozen rectangle with `center`, `height_deg`, `width_deg`, `contains()` and `intersects()`. |
| `BASE32`, `MAX_PRECISION`, `EARTH_RADIUS_KM` | Alphabet, longest supported hash (12) and the radius used for distances. |
| `GeohashError` | `ValueError` subclass for any invalid coordinate, precision, direction or hash. |

## Behaviour worth knowing

- **Alphabet and case.** The geohash base 32 omits `a`, `i`, `l` and `o`.
  Input is accepted in either case and outer whitespace is trimmed; anything
  else invalid is a `GeohashError`. Booleans, NaN and infinity are rejected
  wherever a number is expected.
- **Boundaries.** A coordinate exactly on a cell edge goes to the cell on the
  higher side (north or east), and the right-most cell's east edge is 180.
  `contains` is inclusive on all four edges.
- **Neighbours are geometric.** `neighbor` takes the cell centre, steps by one
  cell width or height and re-encodes, so it is exact at every precision from
  1 to 12. Longitude wraps across ±180; moving past a pole returns `None`
  (and `neighbors` omits that direction).
- **`cover_bbox`** includes every cell that intersects the box, including a
  shared edge, so a box whose edge lands exactly on a cell boundary may pull
  in one extra row or column. Cells are ordered south → north, then west → east.
- **Sizes are approximate.** `precision_for_size` treats a degree of latitude
  as 111.32 km and a degree of longitude as that times cos(latitude), so pass
  the latitude of the area you care about. At high latitudes a cell is much
  narrower east–west than north–south.
- **Distances** use the haversine formula with a mean Earth radius of
  6371.0088 km; that is a sphere, not an ellipsoid, so expect errors of a few
  tenths of a percent against geodesic libraries.

## What the tests pin

- `encode(42.6, -5.6, 5) == 'ezs42'` and `encode(57.64911, 10.40744, 11) ==
  'u4pruydqqvj'` — the two worked examples from the geohash literature — plus
  the exact cell box of `ezs42`.
- Encode/decode round trips at every precision 1–12, prefix nesting, and the
  extremes (poles and antimeridian).
- Neighbour geometry (shared edge, same span, diagonal corner), inverse moves,
  north-then-east == east-then-north, pole edges and longitude wrap.
- `cover_bbox` covers every sampled point in a box, for several precisions.
- Haversine distances against known city pairs.

## Run it

```bash
cd python/geohash-kit
python example.py        # prints encodings, neighbours, a bbox cover and distances
python -m pytest         # 154 tests
```
