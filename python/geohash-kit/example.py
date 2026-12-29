"""Runnable demo for geohash_kit: encode, navigate, cover and measure.

    python example.py
"""

from geohash_kit import (
    common_prefix,
    cover_bbox,
    decode,
    decode_bbox,
    distance_km,
    encode,
    neighbor,
    neighbors,
    precision_for_size,
    truncate,
)

BENGALURU = (12.9716, 77.5946)
CHENNAI = (13.0827, 80.2707)
DELHI = (28.6139, 77.2090)
MUMBAI = (19.0760, 72.8777)


def show(title):
    print(f"\n{title}\n{'-' * len(title)}")


show("Encode: one coordinate at several precisions")
for precision in (4, 5, 6, 9):
    print(f"  Bengaluru, precision {precision}: {encode(*BENGALURU, precision)}")

show("Decode: cell centre and rectangle")
gh = "ezs42"
box = decode_bbox(gh)
lat, lon = decode(gh)
print(f"  {gh!r} centre = ({lat:.6f}, {lon:.6f})")
print(f"  lat [{box.min_lat:.6f}, {box.max_lat:.6f}]  lon [{box.min_lon:.6f}, {box.max_lon:.6f}]")

show("Neighbours of a cell (n, ne, e, se, s, sw, w, nw)")
for direction, cell in neighbors(gh).items():
    print(f"  {direction:>2}  {cell}")
print(f"  north of {encode(90.0, 10.0, 5)} is {neighbor(encode(90.0, 10.0, 5), 'n')}")

show("Shared prefix is shared ground")
city_hash = encode(*BENGALURU, 7)
for name, point in (("Bengaluru", BENGALURU), ("Chennai", CHENNAI), ("Delhi", DELHI), ("Mumbai", MUMBAI)):
    other = encode(*point, 7)
    print(f"  {name:<10} {other}  common prefix with Bengaluru: {common_prefix(city_hash, other)}")
print(f"  ancestor at precision 5: {truncate(city_hash, 5)}")

show("Cover a bounding box at precision 5")
cells = cover_bbox(12.9, 77.5, 13.0, 77.7, 5)
print(f"  {len(cells)} cells: {' '.join(cells)}")

show("Pick a precision for a cell size, and measure distance")
for meters in (5000, 1000, 200):
    print(f"  {meters:>5} m  -> precision {precision_for_size(meters, lat=BENGALURU[0])}")
print(f"  Bengaluru to Chennai: {distance_km(*BENGALURU, *CHENNAI):.1f} km")
print(f"  Delhi to Mumbai:      {distance_km(*DELHI, *MUMBAI):.1f} km")
