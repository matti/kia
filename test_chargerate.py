"""Offline unit and integration tests for charging-rate and ETA power estimation."""

import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from hyundai_kia_connect_api import Vehicle
from hyundai_kia_connect_api.const import ENGINE_TYPES

import autocharge
import chargerate
import server
from commands import HELSINKI

VIN = "ABCDEFGH123456789"
CREDS = f"driver@example.org\n{VIN}\npassword\n\n"


class ChargeRateTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.rate_path = self.tmpdir / "charge_rate.json"
        self.auto_path = self.tmpdir / "auto.json"

    def test_update_points_lifecycle(self):
        pts = chargerate.update_points([], 1000.0, 60, True)
        self.assertEqual(pts, [{"ts": 1000.0, "soc": 60}])

        # Duplicate / older timestamps and unchanged SoC keep earliest timestamp
        self.assertEqual(chargerate.update_points(pts, 1000.0, 61, True), pts)
        self.assertEqual(chargerate.update_points(pts, 950.0, 61, True), pts)
        self.assertEqual(chargerate.update_points(pts, 1100.0, 60, True), pts)

        # Increasing SoC appends
        pts = chargerate.update_points(pts, 1300.0, 61, True)
        self.assertEqual(pts, [{"ts": 1000.0, "soc": 60}, {"ts": 1300.0, "soc": 61}])

        # Pruning drops points older than MAX_SESSION_SPAN_S but retains latest
        pts = chargerate.update_points(pts, 8600.0, 75, True)
        self.assertEqual(pts, [{"ts": 8600.0, "soc": 75}])

        # Gap > MAX_GAP_S or SoC drop resets session
        pts = chargerate.update_points([{"ts": 1000.0, "soc": 60}], 6500.0, 65, True)
        self.assertEqual(pts, [{"ts": 6500.0, "soc": 65}])
        pts = chargerate.update_points([{"ts": 1000.0, "soc": 60}], 1200.0, 58, True)
        self.assertEqual(pts, [{"ts": 1200.0, "soc": 58}])

        # charging=False clears points
        self.assertEqual(chargerate.update_points(pts, 1500.0, 58, False), [])

    def test_estimate_from_points_windows_and_bounds(self):
        # Single point or <2% rise yields None
        self.assertIsNone(chargerate.estimate_from_points([{"ts": 0.0, "soc": 60}]))
        self.assertIsNone(chargerate.estimate_from_points([{"ts": 0.0, "soc": 60}, {"ts": 900.0, "soc": 61}]))
        # 2% under 10 min yields None
        self.assertIsNone(chargerate.estimate_from_points([{"ts": 0.0, "soc": 60}, {"ts": 300.0, "soc": 62}]))

        # Prefers transition point idx >= 1 over initial mid-percent point idx == 0
        # 60% at t=0 (mid-percent), 61% at t=60 (true crossing), 63% at t=660 (10 min -> 2% = 7.68 kW)
        pts = [{"ts": 0.0, "soc": 60}, {"ts": 60.0, "soc": 61}, {"ts": 660.0, "soc": 63}]
        self.assertEqual(chargerate.estimate_from_points(pts), 7.7)

        # DC fast: >=3% over >=2 min without needing 10 min
        dc_fast = [{"ts": 0.0, "soc": 20}, {"ts": 30.0, "soc": 21}, {"ts": 210.0, "soc": 26}]
        # 5% in 180s -> 64 * 0.05 / 0.05 = 64.0 kW
        self.assertEqual(chargerate.estimate_from_points(dc_fast), 64.0)

        # Prefers 30-min sliding window so DC taper reflects recent speed
        taper = [
            {"ts": 0.0, "soc": 10},
            {"ts": 300.0, "soc": 20},
            {"ts": 1500.0, "soc": 60},
            {"ts": 2700.0, "soc": 65},  # 5% over 20 min = 9.6 kW
        ]
        self.assertEqual(chargerate.estimate_from_points(taper), 9.6)

        # Slow 2.3 kW Schuko falls back to >30 min window (2% in 34 min -> 2.3 kW)
        schuko = [{"ts": 0.0, "soc": 60}, {"ts": 2040.0, "soc": 62}]
        self.assertEqual(chargerate.estimate_from_points(schuko), 2.3)

        # Out-of-bounds speeds rejected
        too_slow = [{"ts": 0.0, "soc": 60}, {"ts": 18000.0, "soc": 62}]
        self.assertIsNone(chargerate.estimate_from_points(too_slow))

    def test_estimate_from_eta(self):
        # 62% -> 80% in 95 min (~7.3 kW)
        kw, target = chargerate.estimate_from_eta(62, 95, 80, 80, 32, 100)
        self.assertEqual((kw, target), (7.3, 80))

        # Picks DC limit when remain_min matches est_fast better than est_std
        kw_dc, target_dc = chargerate.estimate_from_eta(40, 30, 80, 90, 28, 120)
        self.assertEqual(target_dc, 90)
        self.assertEqual(kw_dc, 64.0)

        # Picks AC limit when remain_min matches est_std better
        kw_ac, target_ac = chargerate.estimate_from_eta(40, 120, 80, 90, 28, 120)
        self.assertEqual(target_ac, 80)
        self.assertEqual(kw_ac, 12.8)

        # Small delta (<3%) or <5 min returns None power but preserves target
        self.assertEqual(chargerate.estimate_from_eta(78, 15, 80), (None, 80))
        self.assertEqual(chargerate.estimate_from_eta(60, 4, 80), (None, 80))

    def test_record_and_estimate_priority_and_server_integration(self):
        base = datetime(2026, 12, 17, 11, 0, tzinfo=HELSINKI)
        # 1. ETA fallback when only 1 point exists
        res1 = chargerate.record_and_estimate(self.rate_path, {
            "charging": True, "battery_percent": 62, "updated": base.isoformat(),
            "power_kw": None, "remain_min": 95, "ac_limit_percent": 80, "dc_limit_percent": 80,
        })
        self.assertEqual(res1, {
            "power_kw": 7.3, "power_source": "eta",
            "charge_remain_min": 95, "charge_target_percent": 80,
        })
        self.assertEqual(self.rate_path.stat().st_mode & 0o777, 0o600)

        # 2. Rate takes over once >=2% over >=10 min observed
        chargerate.record_sample(self.rate_path, {
            "charging": True, "battery_percent": 63, "updated": (base + timedelta(minutes=1)).isoformat(),
        })
        res2 = chargerate.record_and_estimate(self.rate_path, {
            "charging": True, "battery_percent": 65, "updated": (base + timedelta(minutes=11)).isoformat(),
            "power_kw": None, "remain_min": 75, "ac_limit_percent": 80, "dc_limit_percent": 80,
        })
        self.assertEqual(res2["power_source"], "rate")
        self.assertEqual(res2["power_kw"], 7.7)
        self.assertEqual(res2["charge_remain_min"], 75)

        # 3. Direct car API power wins over rate and ETA
        res3 = chargerate.record_and_estimate(self.rate_path, {
            "charging": True, "battery_percent": 66, "updated": (base + timedelta(minutes=16)).isoformat(),
            "power_kw": 11.2, "remain_min": 60, "ac_limit_percent": 80, "dc_limit_percent": 80,
        })
        self.assertEqual(res3["power_kw"], 11.2)
        self.assertEqual(res3["power_source"], "car")

        # 4. Charging stopped clears persisted points
        res4 = chargerate.record_and_estimate(self.rate_path, {
            "charging": False, "battery_percent": 66, "updated": (base + timedelta(minutes=20)).isoformat(),
            "power_kw": None, "remain_min": 0, "ac_limit_percent": 80, "dc_limit_percent": 80,
        })
        self.assertEqual(res4, {
            "power_kw": None, "power_source": None,
            "charge_remain_min": None, "charge_target_percent": None,
        })
        self.assertEqual(chargerate.load_points(self.rate_path), [])

        # 5. autocharge.run_cycle + server.Service feed rate_path
        store = autocharge.default_store()
        store["config"]["enabled"] = True
        store["config"]["home"] = {"lat": 60.17, "lon": 24.94, "radius_m": 200}
        autocharge.save_store(self.auto_path, store)

        car = Vehicle(id="one", VIN=VIN, engine_type=ENGINE_TYPES.EV, ccu_ccs2_protocol_support=0)
        car.ev_battery_percentage = 61
        car.ev_battery_is_charging = True
        car.ev_battery_is_plugged_in = True
        car.ev_charge_limits_ac = 80
        car.ev_charge_limits_dc = 80
        car.ev_estimated_current_charge_duration = (100, "m")
        car.last_updated_at = base
        car.data = {"Location": {"Date": "20261217090000", "GeoCoord": {"Latitude": 60.17, "Longitude": 24.94}}}
        vm = Mock(pin="", vehicles={"one": car})

        with patch("autocharge.kia.connect", return_value=(vm, car)), \
                patch("autocharge.current_spot_price", return_value=2.0):
            autocharge.run_cycle(io.StringIO(CREDS), self.auto_path, now=base, rate_path=self.rate_path)
        self.assertEqual(len(chargerate.load_points(self.rate_path)), 1)

        car.ev_battery_percentage = 63
        car.ev_estimated_current_charge_duration = (90, "m")
        car.last_updated_at = base + timedelta(minutes=11)
        svc = server.Service(CREDS, auto_path=self.auto_path, rate_path=self.rate_path)
        with patch("kia.connect", return_value=(vm, car)), \
                patch("autocharge.current_spot_price", return_value=2.0):
            reply = svc.request({"version": 1, "argv": ["status", "--cached"]})
        self.assertEqual(reply["data"]["power_kw"], 7.0)
        self.assertEqual(reply["data"]["power_source"], "rate")
        self.assertEqual(reply["data"]["charge_remain_min"], 90)
        self.assertEqual(reply["data"]["charge_target_percent"], 80)


if __name__ == "__main__":
    unittest.main()
