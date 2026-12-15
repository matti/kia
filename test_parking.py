import io
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from hyundai_kia_connect_api import Vehicle

import kia
import client
import parking


class ParkingTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.car = Vehicle(id="one", VIN="ABCDEFGH123456789")
        self.key = parking.vehicle_key(self.car)
        self.zone = ZoneInfo("Europe/Berlin")
        self.start = int(datetime(2026, 12, 14, 23, 55, tzinfo=self.zone).timestamp())
        self.end = self.start + 12 * 60
        self.trip = dict(hhmmss="235500", drive_time=12, distance=7)
        self.data = {"yyyymmdd": "20261214", "trip_list": [self.trip]}
        self.rows = [(self.key, self.start - 240, self.start - 600, 60.17, 24.94),
                     (self.key, self.end + 270, self.end - 35, 60.21, 24.90)]

    def test_only_parking_is_requested(self):
        vm = Mock()
        def park(token, car):
            car.location = (60.17, 24.94, datetime.fromtimestamp(self.start, self.zone))
        vm.api._set_cached_location_park.side_effect = park
        row = parking.sample(vm, self.car, self.start + 10)
        self.assertEqual(row, (self.key, self.start + 10, self.start, 60.17, 24.94))
        vm.api._set_cached_location_park.side_effect = None
        with self.assertRaises(ValueError):
            parking.sample(vm, self.car, self.start + 300)
        vm.api._get_location.assert_not_called()
        vm.force_refresh_vehicle_state.assert_not_called()
        vm.update_vehicle_with_cached_state.assert_not_called()

    def test_midnight_and_retention(self):
        old = self.start - parking.RETENTION - 600
        parking.save(self.db, (self.key, old, old, 60.17, 24.94))
        for row in self.rows * 2:
            parking.save(self.db, row)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM parking").fetchone()[0], 2)
        rows = parking.export(self.db, "2026-12-14")
        self.assertEqual(rows, self.rows)
        parking.match_trips(self.data, rows, self.car, self.zone)
        self.assertEqual(self.trip["start_position"]["latitude"], 60.17)
        self.assertEqual(self.trip["end_position"]["latitude"], 60.21)
        self.assertTrue(self.trip["end_position"]["estimated"])

    def test_no_guess_across_gap_or_another_vehicle(self):
        rows = [("other", *r[1:]) for r in self.rows]
        rows += [(self.key, self.start - 601, self.start - 900, 60.17, 24.94),
                 (self.key, self.end + 100, self.start - 600, 60.17, 24.94),
                 (self.key, self.end + 500, self.end + 400, 60.21, 24.90)]
        parking.match_trips(self.data, rows, self.car, self.zone)
        self.assertIsNone(self.trip["start_position"])
        self.assertIsNone(self.trip["end_position"])

    def test_cli_partial_estimate(self):
        vm = Mock()
        vm.api.data_timezone = self.zone
        self.data["summary"] = dict(distance=7, drive_time=12, avg_speed=35, max_speed=60)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "points"
            with sqlite3.connect(path) as db:
                parking.save(db, self.rows[1])
            db.close()
            out = io.StringIO()
            with redirect_stdout(out), \
                    patch("kia.connect", return_value=(vm, self.car)), \
                    patch("remote.trips", return_value=self.data):
                args = kia.parse_args(["trips", "2026-12-14"])
                self.assertEqual(client.render(args, kia.execute(args, io.StringIO(), path)), 0)
            self.assertIn("Estimated   ? → 60.21000, 24.90000", out.getvalue())
