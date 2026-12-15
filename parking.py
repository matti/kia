"""Passive EU parking observations for one vehicle. No live GPS or controls."""

import hashlib
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import remote

DATABASE = Path("/data/parking.sqlite")
INTERVAL = 300
RETENTION = 90 * 86400


def vehicle_key(car):
    return hashlib.sha256(car.VIN.upper().encode()).hexdigest()


def sample(vm, car, now):
    # The adapter swallows errors. Never reuse an earlier in-memory fix.
    car.location = (None, None, None)
    vm.api._set_cached_location_park(vm.token, car)
    point = remote.extra_status("location", car)
    if not remote.valid_point(point) or not point["position_updated"]:
        raise ValueError("Missing parking fix")
    fix = int(datetime.fromisoformat(point["position_updated"]).timestamp())
    if fix > now + 30:
        raise ValueError("Parking clock ahead")
    return (vehicle_key(car), now, fix, point["latitude"], point["longitude"])


def save(db, row):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS parking(
            vehicle TEXT, observed INTEGER, fix INTEGER, lat REAL, lon REAL,
            PRIMARY KEY(vehicle, observed))""")
        db.execute("DELETE FROM parking WHERE observed < ?", (row[1] - RETENTION,))
        db.execute("INSERT OR REPLACE INTO parking VALUES(?,?,?,?,?)", row)


def export(db, day):
    # Include the boundaries of a Helsinki day and trips ending after midnight.
    midnight = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=remote.HELSINKI)
    start = int(midnight.timestamp())
    end = int((midnight + timedelta(days=2)).timestamp())
    return db.execute("""SELECT vehicle, observed, fix, lat, lon FROM parking
        WHERE observed BETWEEN ? AND ? ORDER BY observed""",
        (start - 3 * 3600, end)).fetchall()


def match_trips(data, rows, car, zone):
    """Estimate endpoints from nearby parking observations, never a live fix."""
    key = vehicle_key(car)
    points = []
    for vehicle, observed, fix, lat, lon in rows:
        if vehicle != key or fix > observed + 30:
            continue
        if remote.valid_point({"latitude": lat, "longitude": lon}):
            points.append((observed, fix, lat, lon))

    def endpoint(point):
        _, stamp, lat, lon = point
        return {"latitude": lat, "longitude": lon, "estimated": True,
                "position_updated": datetime.fromtimestamp(stamp, remote.HELSINKI).isoformat()}

    for trip in data.get("trip_list", []):
        if not trip.get("hhmmss") or not trip.get("drive_time") or not trip.get("distance"):
            continue
        local = datetime.strptime(data["yyyymmdd"] + trip["hhmmss"], "%Y%m%d%H%M%S")
        local = local.replace(tzinfo=zone)
        if local.utcoffset() != local.replace(fold=1).utcoffset():
            continue
        start = int(local.timestamp())
        end = start + trip["drive_time"] * 60
        before = max((p for p in points if start - 2 * INTERVAL <= p[0] <= start
                      and start - 86400 <= p[1] <= start), default=None)
        after = min((p for p in points if start < p[1] and abs(p[1] - end) <= 120),
                    key=lambda p: abs(p[1] - end), default=None)
        trip["start_position"] = endpoint(before) if before else None
        trip["end_position"] = endpoint(after) if after else None


def collect(stream, path=DATABASE):
    from kia import connect
    vm, car = connect(stream)
    row = sample(vm, car, int(time.time()))
    with closing(sqlite3.connect(path)) as db:
        save(db, row)


def enrich(path, data, day, car, zone):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        match_trips(data, export(db, day), car, zone)
