"""Offline unit tests for 24/7 spot-price bracket auto-charging."""

import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from hyundai_kia_connect_api import Vehicle
from hyundai_kia_connect_api.const import ENGINE_TYPES, ORDER_STATUS

import autocharge
import kia
import server
from commands import HELSINKI
from remote import CliError

VIN = "ABCDEFGH123456789"
CREDS = f"driver@example.org\n{VIN}\npassword\n\n"
HOME = {"lat": 60.1700, "lon": 24.9400, "radius_m": 200}


class AutoChargeTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.tmpdir / "auto.json"

    def base_config(self, **overrides):
        cfg = autocharge.default_store()["config"]
        cfg["enabled"] = True
        cfg["home"] = dict(HOME)
        cfg.update(overrides)
        return cfg

    def base_state(self, **overrides):
        st = autocharge.default_store()["state"]
        st.update(overrides)
        return st

    def obs(self, **overrides):
        data = {
            "battery_percent": 45,
            "charging": False,
            "plugged_in": None,
            "ac_limit_percent": 80,
            "dc_limit_percent": 80,
            "charge_schedule": False,
            "updated": "2026-12-16T17:00:00+02:00",
            "lat": 60.1701,
            "lon": 24.9401,
        }
        data.update(overrides)
        return data

    def test_parse_brackets_and_target_lookup(self):
        parsed = autocharge.parse_brackets(["15:30", "3:80", "6,5:70", "-1:90"])
        self.assertEqual(
            parsed,
            [
                {"max_snt": -1.0, "target_percent": 90},
                {"max_snt": 3.0, "target_percent": 80},
                {"max_snt": 6.5, "target_percent": 70},
                {"max_snt": 15.0, "target_percent": 30},
            ],
        )
        defaults = autocharge.DEFAULT_BRACKETS
        for price, expected in [(-1.0, 80), (3.0, 80), (3.01, 70), (6.0, 70),
                                (10.0, 50), (15.0, 30), (15.01, 0), (40.0, 0)]:
            self.assertEqual(autocharge.target_for_price(defaults, price), expected)
        self.assertEqual(autocharge.max_target_limit(defaults), 80)

        for bad in ([], ["bad"], ["10:5"], ["10:101"], ["10:50.5"], ["10:50", "10:60"]):
            with self.assertRaises(CliError):
                autocharge.parse_brackets(bad)

    def test_distance_m(self):
        self.assertAlmostEqual(autocharge.distance_m(60.17, 24.94, 60.17, 24.94), 0.0, places=2)
        delta = autocharge.distance_m(60.170, 24.94, 60.171, 24.94)
        self.assertTrue(105 < delta < 120)

    def test_decide_geofence_and_disabled(self):
        cfg = self.base_config(enabled=False)
        st = self.base_state()
        self.assertEqual(autocharge.decide(cfg, st, self.obs(), 2.0, 1000)[0], "noop")
        self.assertEqual(autocharge.decide(cfg, st, self.obs(), 2.0, 1000, evaluate_disabled=True)[0], "start")

        cfg_on = self.base_config()
        st_active = self.base_state(paused_by_auto=True, manual_override="charging")
        action, reason, new_st = autocharge.decide(cfg_on, st_active, self.obs(lat=60.20, lon=24.94), 2.0, 1000)
        self.assertEqual(action, "noop")
        self.assertIn("away from home", reason)
        self.assertFalse(new_st["paused_by_auto"])
        self.assertIsNone(new_st["manual_override"])

        action, reason, _ = autocharge.decide(cfg_on, st, self.obs(lat=None, lon=None), 2.0, 1000)
        self.assertEqual((action, reason), ("noop", "location unknown"))

    def test_decide_brackets_hysteresis_cable_and_overrides(self):
        cfg = self.base_config()
        st = self.base_state()

        # 40 snt stops active charging; 9 snt stops at 50% but keeps charging at 45%
        self.assertEqual(autocharge.decide(cfg, st, self.obs(charging=True, battery_percent=20), 40.0, 1000)[0], "stop")
        self.assertEqual(autocharge.decide(cfg, st, self.obs(charging=True, battery_percent=50), 9.0, 1000)[0], "stop")
        self.assertEqual(autocharge.decide(cfg, st, self.obs(charging=True, battery_percent=45), 9.0, 1000)[0], "noop")

        # Hysteresis: target 50% -> waits at 49%, starts at 48%
        self.assertEqual(autocharge.decide(cfg, st, self.obs(battery_percent=49), 9.0, 1000)[0], "noop")
        self.assertEqual(autocharge.decide(cfg, st, self.obs(battery_percent=48), 9.0, 1000)[0], "start")

        # Resumes after auto pause when price drops (target 80% at 2 snt)
        st_paused = self.base_state(paused_by_auto=True)
        self.assertEqual(autocharge.decide(cfg, st_paused, self.obs(battery_percent=45), 2.0, 1000)[0], "start")

        # Unplugged cable blocks start and clears paused_by_auto
        action, _, new_st = autocharge.decide(cfg, st_paused, self.obs(plugged_in=False), 2.0, 1000)
        self.assertEqual(action, "noop")
        self.assertFalse(new_st["paused_by_auto"])

        # Ambiguous plugged_in=None retries only after updated timestamp changes
        st_failed = self.base_state(last_failed_updated="2026-12-16T17:00:00+02:00")
        self.assertEqual(autocharge.decide(cfg, st_failed, self.obs(), 2.0, 1000)[0], "noop")
        self.assertEqual(autocharge.decide(cfg, st_failed, self.obs(updated="2026-12-16T17:05:00+02:00"), 2.0, 1000)[0], "start")

        # Cooldown prevents rapid retries
        st_recent = self.base_state(last_action_at=900)
        self.assertEqual(autocharge.decide(cfg, st_recent, self.obs(), 2.0, 1000)[0], "noop")

        # Manual overrides hold until session ends
        st_man_chg = self.base_state(manual_override="charging")
        self.assertEqual(autocharge.decide(cfg, st_man_chg, self.obs(charging=True), 40.0, 1000)[0], "noop")
        _, _, cleared = autocharge.decide(cfg, st_man_chg, self.obs(charging=False, battery_percent=60), 40.0, 1000)
        self.assertIsNone(cleared["manual_override"])

        st_man_stop = self.base_state(manual_override="stopped")
        self.assertEqual(autocharge.decide(cfg, st_man_stop, self.obs(charging=False, battery_percent=30), 1.0, 1000)[0], "noop")

    def test_run_cycle_integration_and_failure_handling(self):
        store = autocharge.default_store()
        store["config"]["enabled"] = True
        store["config"]["home"] = dict(HOME)
        autocharge.save_store(self.path, store)

        car = Vehicle(id="one", VIN=VIN, engine_type=ENGINE_TYPES.EV, ccu_ccs2_protocol_support=0)
        car.ev_battery_percentage = 40
        car.ev_battery_is_charging = False
        car.ev_battery_is_plugged_in = None
        car.ev_charge_limits_ac = 100
        car.ev_charge_limits_dc = 90
        car.last_updated_at = datetime(2026, 12, 16, 17, 0, tzinfo=HELSINKI)
        car.data = {"Location": {"Date": "20261216150000", "GeoCoord": {"Latitude": 60.1701, "Longitude": 24.9401}}}
        vm = Mock(pin="", vehicles={"one": car})
        vm.check_action_status.return_value = ORDER_STATUS.SUCCESS
        vm.set_charge_limits.return_value = "limit-1"
        vm.start_charge.return_value = "start-1"
        vm.stop_charge.return_value = "stop-1"

        now = datetime(2026, 12, 16, 17, 5, tzinfo=HELSINKI)
        with patch("autocharge.kia.connect", return_value=(vm, car)), \
                patch("autocharge.current_spot_price", return_value=2.5), \
                patch("kia.time.sleep"):
            # Dry run sends nothing
            dry = autocharge.run_cycle(io.StringIO(CREDS), self.path, dry_run=True, now=now)
            self.assertEqual((dry["action"], dry["result"]), ("start", "dry run, nothing sent"))
            vm.start_charge.assert_not_called()

            # Start enforces 80% hardware AC cap first, then starts charging
            res = autocharge.run_cycle(io.StringIO(CREDS), self.path, now=now)
            self.assertEqual((res["action"], res["result"]), ("start", "confirmed"))
            vm.set_charge_limits.assert_called_once_with("one", 80, 90)
            vm.start_charge.assert_called_once_with("one")

            # Price jumps to 40 snt while charging -> stops and sets paused_by_auto
            car.ev_battery_is_charging = True
            with patch("autocharge.current_spot_price", return_value=40.0):
                stop_res = autocharge.run_cycle(io.StringIO(CREDS), self.path, now=now)
            self.assertEqual((stop_res["action"], stop_res["result"]), ("stop", "confirmed"))
            self.assertTrue(autocharge.load_store(self.path)["state"]["paused_by_auto"])

            # Rejected start records last_failed_updated cleanly
            car.ev_battery_is_charging = False
            vm.check_action_status.return_value = ORDER_STATUS.FAILED
            st = autocharge.load_store(self.path)
            st["state"]["paused_by_auto"] = False
            st["state"]["last_action_at"] = None
            autocharge.save_store(self.path, st)
            fail_res = autocharge.run_cycle(io.StringIO(CREDS), self.path, now=now)
            self.assertEqual(fail_res["result"], "rejected")
            self.assertIsNotNone(autocharge.load_store(self.path)["state"]["last_failed_updated"])

    def test_server_rpc_and_manual_override(self):
        svc = server.Service(CREDS, auto_path=self.path)
        with patch("autocharge.current_spot_price", return_value=5.5):
            # Cannot enable without home geofence
            no_home = svc.request({"version": 1, "argv": ["auto", "on"]})
            self.assertEqual(no_home["code"], 1)
            self.assertIn("kia auto home", no_home["error"])

            # Set home via explicit coords, enable, update brackets, check status
            home_reply = svc.request({"version": 1, "argv": ["auto", "home", "60.17", "24.94"]})
            self.assertEqual(home_reply["code"], 0)
            self.assertNotIn("60.17", json.dumps(home_reply))
            self.assertTrue(home_reply["data"]["home_configured"])

            on_reply = svc.request({"version": 1, "argv": ["auto", "on"]})
            self.assertTrue(on_reply["data"]["enabled"])

            br_reply = svc.request({"version": 1, "argv": ["auto", "brackets", "4:80", "12:40"]})
            self.assertEqual(br_reply["data"]["target_percent"], 40)

            # Manual charge start sets override
            with patch("kia.execute", return_value={"code": 0, "data": {"command": "charge", "action": "start", "result": "confirmed"}}):
                svc.request({"version": 1, "argv": ["charge", "start"]})
            self.assertEqual(autocharge.load_store(self.path)["state"]["manual_override"], "charging")

            off_reply = svc.request({"version": 1, "argv": ["auto", "off"]})
            self.assertFalse(off_reply["data"]["enabled"])

    def test_max_price_next_slot_and_classify_state(self):
        brackets = autocharge.DEFAULT_BRACKETS
        self.assertEqual(autocharge.max_price_to_start(brackets, 60), 6.0)
        self.assertEqual(autocharge.max_price_to_start(brackets, 78), 3.0)
        self.assertIsNone(autocharge.max_price_to_start(brackets, 79))
        self.assertIsNone(autocharge.max_price_to_start(brackets, None))

        now = datetime(2026, 12, 16, 23, 0, tzinfo=HELSINKI)
        slots = [
            {"start": now - timedelta(minutes=15), "end": now, "price": 1.0},
            {"start": now + timedelta(minutes=60), "end": now + timedelta(minutes=75), "price": 12.0},
            {"start": now + timedelta(minutes=180), "end": now + timedelta(minutes=195), "price": 4.5},
        ]
        ns = autocharge.next_charge_slot(brackets, 60, 2, slots, now)
        self.assertEqual(ns["hhmm"], "02:00")
        self.assertEqual(ns["price_snt"], 4.5)
        self.assertEqual(ns["target_percent"], 70)

        far_slots = [
            {"start": now + timedelta(hours=26), "end": now + timedelta(hours=26, minutes=15), "price": 2.0},
        ]
        far_ns = autocharge.next_charge_slot(brackets, 60, 2, far_slots, now)
        self.assertEqual(far_ns["hhmm"], (now + timedelta(hours=26)).strftime("%a %H:%M"))
        self.assertIsNone(autocharge.next_charge_slot(brackets, 60, 2, slots[:2], now))

        cfg = self.base_config()
        st = self.base_state()
        obs = self.obs()
        self.assertEqual(autocharge.classify_state(cfg, st, obs, "stop", "stopping", 10.8, True, 6.0), "stopping")
        self.assertEqual(autocharge.classify_state(cfg, st, obs, "start", "starting", 2.0, True, 6.0), "starting")
        self.assertEqual(autocharge.classify_state(cfg, st, obs, "noop", "spot price unavailable", None, True, 6.0), "unavailable")
        self.assertEqual(autocharge.classify_state(cfg, st, obs, "noop", "away from home", 2.0, False, 6.0), "away")
        self.assertEqual(autocharge.classify_state(cfg, st, obs, "noop", "location unknown", 2.0, None, 6.0), "unavailable")
        self.assertEqual(autocharge.classify_state(cfg, st, self.obs(charging=None), "noop", "charging state unknown", 2.0, True, 6.0), "unavailable")
        self.assertEqual(autocharge.classify_state(cfg, st, self.obs(charging=True), "noop", "charging", 2.0, True, 6.0), "charging")
        self.assertEqual(autocharge.classify_state(cfg, self.base_state(manual_override="charging"), self.obs(charging=True), "noop", "manual", 10.0, True, 6.0), "manual_charging")
        self.assertEqual(autocharge.classify_state(cfg, self.base_state(manual_override="stopped"), obs, "noop", "manual", 2.0, True, 6.0), "manual_stopped")
        self.assertEqual(autocharge.classify_state(cfg, st, self.obs(plugged_in=False), "noop", "unplugged", 2.0, True, 6.0), "unplugged")
        self.assertEqual(autocharge.classify_state(cfg, st, obs, "noop", "cooldown active", 2.0, True, 6.0), "cooldown")
        self.assertEqual(autocharge.classify_state(cfg, st, obs, "noop", "waiting for cable or vehicle update", 2.0, True, 6.0), "waiting")
        self.assertEqual(autocharge.classify_state(cfg, st, self.obs(battery_percent=80), "noop", "waiting", 2.0, True, None), "at_cap")
        self.assertEqual(autocharge.classify_state(cfg, self.base_state(paused_by_auto=True), obs, "noop", "waiting", 10.8, True, 6.0), "paused")
        self.assertEqual(autocharge.classify_state(cfg, st, obs, "noop", "waiting", 10.8, True, 6.0), "waiting")

    def test_evaluate_car_privacy_overrides_and_offline(self):
        car = Vehicle(id="one", VIN=VIN, engine_type=ENGINE_TYPES.EV, ccu_ccs2_protocol_support=0)
        car.ev_battery_percentage = 40
        car.ev_battery_is_charging = False
        car.ev_battery_is_plugged_in = True
        car.last_updated_at = datetime(2026, 12, 16, 23, 0, tzinfo=HELSINKI)
        car.data = {"Location": {"Date": "20261216210000", "GeoCoord": {"Latitude": 60.1701, "Longitude": 24.9401}}}

        store = autocharge.default_store()
        autocharge.save_store(self.path, store)
        self.assertIsNone(autocharge.evaluate_car(car, self.path))

        store["config"]["enabled"] = True
        store["config"]["home"] = dict(HOME)
        store["state"]["paused_by_auto"] = True
        autocharge.save_store(self.path, store)

        now = datetime(2026, 12, 16, 23, 5, tzinfo=HELSINKI)
        slots = [{"start": now + timedelta(hours=2), "end": now + timedelta(hours=2, minutes=15), "price": 5.0}]
        with patch("autocharge.current_spot_price", return_value=10.8), \
                patch("autocharge.upcoming_slots", return_value=slots):
            info = autocharge.evaluate_car(
                car, self.path,
                status_data={"battery_percent": 60, "charging": True, "plugged_in": True,
                             "updated": "2026-12-16T23:05:00+02:00"},
                now=now,
            )
        self.assertEqual(info["state"], "stopping")
        self.assertEqual(info["action"], "stop")
        self.assertEqual(info["need_max_snt"], 6.0)
        self.assertEqual(info["next_start"]["hhmm"], "01:05")
        dumped = json.dumps(info)
        self.assertNotIn("60.17", dumped)
        self.assertNotIn("24.94", dumped)

        with patch("autocharge.current_spot_price", return_value=None), \
                patch("autocharge.spot.fetch_prices", side_effect=CliError("offline")):
            offline = autocharge.evaluate_car(car, self.path, now=now)
        self.assertEqual(offline["state"], "unavailable")
        self.assertIsNone(offline["next_start"])

    def test_server_status_attaches_auto_and_wakes_poll(self):
        store = autocharge.default_store()
        store["config"]["enabled"] = True
        store["config"]["home"] = dict(HOME)
        autocharge.save_store(self.path, store)

        car = Vehicle(id="one", VIN=VIN, engine_type=ENGINE_TYPES.EV, ccu_ccs2_protocol_support=0)
        car.ev_battery_percentage = 60
        car.ev_battery_is_charging = True
        car.ev_battery_is_plugged_in = True
        car.last_updated_at = datetime(2026, 12, 16, 23, 5, tzinfo=HELSINKI)
        car.data = {"Location": {"Date": "20261216210000", "GeoCoord": {"Latitude": 60.1701, "Longitude": 24.9401}}}
        vm = Mock(pin="", vehicles={"one": car})

        svc = server.Service(CREDS, auto_path=self.path)
        svc.next_auto = 999999
        with patch("kia.connect", return_value=(vm, car)), \
                patch("autocharge.current_spot_price", return_value=10.8), \
                patch("autocharge.upcoming_slots", return_value=None):
            live_reply = svc.request({"version": 1, "argv": ["status"]})
            self.assertEqual(live_reply["data"]["auto"]["state"], "stopping")
            self.assertEqual(svc.next_auto, 0)

            svc.next_auto = 999999
            cached_reply = svc.request({"version": 1, "argv": ["status", "--cached"]})
            self.assertEqual(cached_reply["data"]["auto"]["state"], "stopping")
            self.assertEqual(svc.next_auto, 999999)

            store["state"]["last_action_at"] = 1_000_000.0
            autocharge.save_store(self.path, store)
            with patch("server.time.time", return_value=1_000_030.0):
                svc.request({"version": 1, "argv": ["status"]})
            self.assertEqual(svc.next_auto, 999999)


if __name__ == "__main__":
    unittest.main()
