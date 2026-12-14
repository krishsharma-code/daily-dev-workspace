"""Runnable demo for interval_tree: booking conflicts and free slots.

    python example.py
"""

from datetime import datetime, timedelta

from interval_tree import Interval, IntervalTree, merge_intervals

DAY = datetime(2026, 12, 15, 0, 0)

# room -> (start hour, start minute, length in minutes)
ROOMS = {
    "Aurora": [(9, 0, 120), (13, 0, 90), (16, 0, 60)],
    "Basalt": [(9, 30, 150), (14, 0, 60)],
    "Coral": [(8, 0, 60), (11, 0, 120), (15, 0, 180)],
}


def at(hour, minute=0):
    return DAY + timedelta(hours=hour, minutes=minute)


def show(interval):
    return f"{interval.start:%H:%M}-{interval.end:%H:%M}"


bookings = IntervalTree()
for room, slots in ROOMS.items():
    for hour, minute, length in slots:
        start = at(hour, minute)
        bookings.add(start, start + timedelta(minutes=length), room)

print(f"{len(bookings)} bookings loaded\n")

print("1. Who is busy at 10:15?")
for interval in bookings.at(at(10, 15)):
    print(f"   {interval.payload:<7} {show(interval)}")

print("\n2. What collides with a 13:00-15:30 all-hands?")
for interval in bookings.overlapping(Interval(at(13), at(15, 30))):
    print(f"   {interval.payload:<7} {show(interval)}")

print("\n3. Free windows between 09:00 and 19:00 across all rooms")
for gap in bookings.gaps(at(9), at(19)):
    minutes = int(gap.duration.total_seconds() // 60)
    print(f"   {show(gap)}  ({minutes} min)")

print("\n4. Busy time per room, counting double bookings once")
per_room = {}
for interval in bookings:
    per_room.setdefault(interval.payload, IntervalTree()).add(interval)
for room in sorted(per_room):
    tree = per_room[room]
    print(f"   {room:<7} {tree.covered_length()}")

print("\n5. Merge every booking into contiguous busy blocks")
for block in merge_intervals(bookings, touching=True):
    print(f"   {show(block)}")

print("\n6. Cancel the Coral 11:00-13:00 booking, then re-check 11:30")
bookings.remove(at(11), at(13), "Coral")
print(f"   busy at 11:30: {[iv.payload for iv in bookings.at(at(11, 30))]}")
