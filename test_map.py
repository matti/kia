"""Public example coordinates and synthetic vector tiles only."""

import gzip
import json
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mapbox_vector_tile
from hyundai_kia_connect_api import Vehicle

import kia
import remote
from dashboard import detail_rows
from streetmap import Map, WATER, location, mobile_map, project, safe_name


class MapTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = {"latitude": 60.17, "longitude": 24.94, "position_updated": None}

    def tile(self):
        x, y = project(60.17, 24.94, 14)
        xi, yi = int(x), int(y)
        cx, cy = int((x - xi) * 4096), int((y - yi) * 4096)
        payload = mapbox_vector_tile.encode({
            "name": "street_labels",
            "features": [{"geometry": {"type": "LineString",
                                       "coordinates": [[cx - 400, cy - 250], [cx + 400, cy - 250]]},
                          "properties": {"name": "Main Street", "kind": "primary"}}],
        }, default_options={"y_coord_down": True})
        db = sqlite3.connect(self.root / "example.mbtiles")
        db.execute("CREATE TABLE metadata (name, value)")
        db.executemany("INSERT INTO metadata VALUES (?, ?)",
                       [("bounds", "24,60,25,61"), ("maxzoom", "14")])
        db.execute("CREATE TABLE tiles (zoom_level, tile_column, tile_row, tile_data)")
        db.execute("INSERT INTO tiles VALUES (14, ?, ?, ?)",
                   (xi, 2**14 - yi - 1, gzip.compress(payload)))
        db.commit()
        db.close()

    def test_mobile_map_reads_local_labels(self):
        self.assertIsNone(mobile_map(self.data, self.root))
        self.tile()
        with patch("requests.Session.request", side_effect=AssertionError):
            result = mobile_map(self.data, self.root)
        self.assertEqual(result["labels"][0][-1], "Main Street")
        json.dumps(result, allow_nan=False)

    def test_map_center_north_and_no_network(self):
        self.tile()
        with patch("requests.Session.request", side_effect=AssertionError):
            for columns in (32, 38, 72, 81, 132):
                for color in (True, False):
                    view = location(self.data, columns, 24, 16, color, self.root)
                    self.assertEqual("\033[" in view, color)
                    plain = re.sub(r"\033\[[0-9;]*m", "", view)
                    rows = plain.splitlines()
                    self.assertLess(max(map(len, rows)), columns)
                    self.assertIn("© OpenStreetMap", plain)
                    top = next(i for i, row in enumerate(rows) if "↑ N" in row)
                    marker = rows[top + 7]
                    self.assertEqual(marker.index("◆"), len(marker) // 2)
                    self.assertLess(plain.index("Main Street"), plain.rindex(" ◆ "))
                    self.assertIn("100 m", plain)

    def test_shop_at_car_position_keeps_marker_visible(self):
        canvas = Map(55, 15, 10)
        shop = {"properties": {"shop": "furniture", "name": "Example Store"},
                "geometry": {"type": "Point", "coordinates": [54, 28]}}
        canvas.tile({"pois": {"extent": 100, "features": [shop]}}, 0, 0, 50)
        rows = canvas.render(False)
        self.assertIn("Example Store", "\n".join(rows))
        self.assertEqual(rows[7][27], "◆")

    def test_projection_and_holes(self):
        self.assertEqual(project(0, 0, 14), (8192, 8192))
        canvas = Map(9, 9, 1)
        canvas.area([[(0, 0), (9, 0), (9, 9), (0, 9), (0, 0)],
                     [(3, 3), (6, 3), (6, 6), (3, 6), (3, 3)]], WATER)
        self.assertEqual(canvas.bg[2][4], WATER)
        self.assertNotEqual(canvas.bg[4][4], WATER)

    def test_fallbacks(self):
        self.assertNotIn("\033", safe_name("Test\033[31m\n"))
        self.assertIn("60.170000", location(self.data, 80, 24, 16, True, self.root))
        self.data["latitude"] = None
        self.assertIn("no usable", location(self.data, 80, 24, 16, False, self.root))

    def test_two_independent_points(self):
        car = Vehicle(id="one")
        car.location = (60.17, 24.94, None)
        car.data = {"Location": {"Date": "20261215070000.000",
                                 "GeoCoord": {"Latitude": 60.16, "Longitude": 24.92}}}
        self.assertEqual(remote.extra_status("location", car)["latitude"], 60.17)
        point = remote.vehicle_point(car)
        self.assertEqual(point["latitude"], 60.16)
        self.assertEqual(point["position_updated"], "2026-12-15T09:00:00+02:00")
        self.assertTrue(kia.parse_args(["location", "--vehicle"]).vehicle)

    def test_merged_status(self):
        self.assertEqual(kia.parse_args(["details"]).command, "status")
        car = Vehicle(id="one")
        car.front_left_window_is_open = True
        car.car_battery_percentage = 99
        car.data = {"Cabin": {"HVAC": {"Row1": {"Driver": {"Blower": {"SpeedLevel": 3}}}}}}
        summary = kia.snapshot(car, "status")
        self.assertIs(summary["front_left_window_is_open"], True)
        self.assertNotIn("latitude", summary)
        rows = dict(detail_rows(summary))
        self.assertIn("FL", rows["Windows open"])
        self.assertEqual(rows["12 V battery"], "99%")
        self.assertEqual(rows["Blower level"], "3")
        json.dumps(summary)

    def test_alternate_departure_fields(self):
        car = Vehicle(id="one")
        second = {"Activation": 0, "Defrost": 0, "Temperature": "OFF", "TemperatureUnit": 0}
        car.data = {"Green": {"Reservation": {"Departure": {"Climate2": second}}}}
        data = remote.settings(car)
        self.assertIs(data["departure_2_climate_enabled"], False)
        self.assertIs(data["departure_2_climate_defrost"], False)
        self.assertIsNone(data["departure_2_climate_temperature"])
        second["Temperature"] = "23.5"
        self.assertEqual(remote.settings(car)["departure_2_climate_temperature"], 23.5)
        car.ev_second_departure_climate_temperature = (21, "°C")
        self.assertEqual(remote.settings(car)["departure_2_climate_temperature"], 21)
