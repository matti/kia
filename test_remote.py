import io
import json
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import UTC, datetime, time, timedelta
from unittest.mock import Mock, patch

from hyundai_kia_connect_api import Token, Vehicle, VehicleManager
from hyundai_kia_connect_api.const import ENGINE_TYPES, ORDER_STATUS

import kia
import client
import remote

VIN = "ABCDEFGH123456789"
ENTRY = f"driver@example.org\n{VIN}\npassword\n\n"


class RemoteTest(unittest.TestCase):
    def setUp(self):
        self.car = Vehicle(id="one", VIN=VIN, engine_type=ENGINE_TYPES.EV,
                           ccu_ccs2_protocol_support=0)
        self.vm = Mock(pin="", vehicles={"one": self.car})
        self.vm.check_action_status.return_value = ORDER_STATUS.SUCCESS
        self.manager = self.enterContext(patch("kia.VehicleManager", return_value=self.vm))
        self.enterContext(patch("time.sleep"))
        self.enterContext(patch("time.time", return_value=1800000001))

    def invoke(self, command):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            args = kia.parse_args(command.split())
            code = client.render(args, kia.execute(args, io.StringIO(ENTRY)))
        return code, out.getvalue(), err.getvalue()

    def update(self, target, age=0, unit=0):
        self.car.last_updated_at = datetime.fromtimestamp(1800000001 - age, UTC)
        temp = {"Temperature": {"Value": target, "Unit": unit}}
        stamp = self.car.last_updated_at.strftime("%Y%m%d%H%M%S")
        self.car.data = {"Date": stamp, "Cabin": {"HVAC": {"Row1": {"Driver": temp}}}}

    def test_difference_is_visible_and_successful(self):
        self.update("25.0")
        code, out, _ = self.invoke("heat 30")
        self.assertEqual(code, 0)
        self.assertIn("Requested 30 °C", out)
        self.assertIn("Car target 25 °C", out)
        self.vm.start_climate.assert_called_once()
        self.assertEqual(self.vm.start_climate.call_args.args[1].set_temp, 30)
        self.vm.force_refresh_vehicle_state.assert_not_called()

    def test_wait_for_fresh_target(self):
        self.update(21, age=60)
        values = iter([(21, 60), (25, 0)])
        self.vm.update_vehicle_with_cached_state.side_effect = lambda _: self.update(*next(values))
        code, out, _ = self.invoke("heat 30 --json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["reported_celsius"], 25)
        self.assertEqual(json.loads(out)["celsius"], 30)
        self.vm.start_climate.assert_called_once()

    def test_subsecond_timestamp(self):
        self.update(25)
        self.car.data["Date"] += ".909"
        self.assertEqual(remote.readback(self.vm, self.car, 1800000001.5), 25)
        self.assertIsNone(remote.readback(self.vm, self.car, 1800000001.95))

    def test_no_invented_target(self):
        for target, age in [(22, 300), ("OFF", 0), (None, 0), ("nan", 0)]:
            self.car._last_updated_at = None
            self.update(target, age)
            code, out, _ = self.invoke("heat 30 --json")
            self.assertEqual(code, 0)
            self.assertIsNone(json.loads(out)["reported_celsius"])
        self.update("77", unit=1)
        self.assertEqual(remote.setpoint(self.car), 25)
        self.car.data.pop("Date")
        self.assertIsNone(json.loads(self.invoke("heat 30 --json")[1])["reported_celsius"])

    def test_readback_failure_preserves_ack(self):
        self.vm.update_vehicle_with_cached_state.side_effect = RuntimeError("private")
        code, out, err = self.invoke("heat 30")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("target unavailable", out)
        self.vm.start_climate.assert_called_once()

    def test_rejection_skips_readback(self):
        self.vm.check_action_status.return_value = ORDER_STATUS.FAILED
        self.assertEqual(self.invoke("heat 30")[0], 1)
        self.vm.update_vehicle_with_cached_state.assert_not_called()

    def test_charge_controls_work_with_unknown_cable(self):
        for action in ("start", "stop"):
            code, out, _ = self.invoke(f"charge {action}")
            self.assertEqual(code, 0)
            self.assertIn("confirmed", out)
        self.vm.start_charge.assert_called_once_with("one")
        self.vm.stop_charge.assert_called_once_with("one")
        self.vm.start_climate.assert_not_called()
        self.vm.stop_climate.assert_not_called()
        self.assertEqual(self.invoke("charge limit 80 90")[0], 0)
        self.vm.set_charge_limits.assert_called_once_with("one", 80, 90)

    def test_charge_read_has_no_side_effects(self):
        self.car.ev_charge_limits_ac = 80
        for command in ("charge --json", "charge status --json"):
            code, out, _ = self.invoke(command)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["ac_limit_percent"], 80)
        self.vm.start_charge.assert_not_called()
        self.vm.stop_charge.assert_not_called()

    def test_all_dry_runs_are_offline(self):
        for command in ("fry", "charge stop", "charge start", "charge limit 80", "lock", "unlock",
                        "windows vent", "valet on", "lights", "horn", "navigate 60 24",
                        "port close", "schedule heat 07:30 23", "schedule charge 22:00 06:00"):
            code, out, _ = self.invoke(command + " --dry-run --json")
            self.assertEqual(code, 0)
            self.assertIn("nothing sent", json.loads(out)["result"])
        fry_plan = json.loads(self.invoke("fry --dry-run --json")[1])
        self.assertEqual((fry_plan["command"], fry_plan["celsius"], fry_plan["minutes"],
                          fry_plan["defrost"], fry_plan["wheel"], fry_plan["rear"],
                          fry_plan["seats"]),
                         ("heat", 23.0, 30, True, True, False, {"driver": "high"}))
        self.manager.assert_not_called()

    def test_pin_required_before_control(self):
        code, _, err = self.invoke("windows open")
        self.assertEqual(code, 1)
        self.assertIn("kia pin", err)
        self.vm.set_windows_state.assert_not_called()

    def test_read_commands(self):
        self.vm.api._get_location.return_value = {
            "coord": {"lat": 60.17, "lon": 24.94}, "time": "20270115080001"}
        for command in ("details", "schedule", "charge"):
            code, out, _ = self.invoke(command + " --json")
            self.assertEqual(code, 0, command)
            json.loads(out)
        self.assertEqual(self.vm.force_refresh_vehicle_state.call_count, 3)

        self.vm.force_refresh_vehicle_state.reset_mock()
        for command in ("status --cached", "charge --cached", "schedule --cached",
                        "location", "trips 2026-10", "trips 2026-10-10"):
            code, out, _ = self.invoke(command + " --json")
            self.assertEqual(code, 0, command)
            json.loads(out)
        self.vm.update_month_trip_info.assert_called_once_with("one", "202610")
        self.vm.update_day_trip_info.assert_called_once_with("one", "20261010")
        self.vm.force_refresh_vehicle_state.assert_not_called()

    def test_location_uses_direct_gps_before_any_cache(self):
        stamp = datetime.fromtimestamp(1800000001, UTC)
        self.vm.api._get_location.return_value = {
            "coord": {"lat": 60.17, "lon": 24.94}, "time": stamp.strftime("%Y%m%d%H%M%S")}
        self.car.location = (60.11, 24.9, stamp - timedelta(minutes=10))
        code, out, err = self.invoke("location --json")
        self.assertEqual((code, err), (0, ""))
        point = json.loads(out)
        self.assertTrue(point["fresh"])
        self.assertEqual(point["latitude"], 60.17)
        self.assertEqual(datetime.fromisoformat(point["position_updated"]), stamp)
        self.vm.api._get_location.assert_called_once_with(self.vm.token, self.car)
        self.vm.update_vehicle_with_cached_state.assert_not_called()
        self.vm.force_refresh_vehicle_state.assert_not_called()

    def test_cached_choice_uses_gps_time_without_waking_car(self):
        stamp = datetime.fromtimestamp(1800000001, UTC)
        self.car.data = {"Location": {"Date": stamp.strftime("%Y%m%d%H%M%S"),
                                     "GeoCoord": {"Latitude": 60.16, "Longitude": 24.92}}}
        self.car.location = (60.11, 24.9, stamp - timedelta(minutes=10))
        self.assertEqual(json.loads(self.invoke("location --cached --json")[1])["latitude"], 60.16)
        self.car.location = (60.11, 24.9, stamp + timedelta(seconds=1))
        self.assertEqual(json.loads(self.invoke("location --cached --json")[1])["latitude"], 60.11)
        self.assertEqual(json.loads(self.invoke("location --vehicle --json")[1])["latitude"], 60.16)
        self.vm.api._get_location.assert_not_called()
        self.vm.force_refresh_vehicle_state.assert_not_called()

    def test_location_does_not_pass_stale_or_invalid_points_off_as_live(self):
        stamp = datetime.fromtimestamp(1800000001, UTC)
        self.car.location = (60.11, 24.9, stamp - timedelta(minutes=10))
        for gps in (None, {"coord": {"lat": 0, "lon": 0}},
                    {"coord": {"lat": 60.17, "lon": 24.94}, "time": "20250101120000"},
                    {"coord": {"lat": 60.17, "lon": 24.94}}):
            self.vm.api._get_location.return_value = gps
            data = json.loads(self.invoke("location --json")[1])
            self.assertFalse(data["fresh"])
            self.assertIn("No fresh GPS fix", data["warning"])
            self.assertEqual(data["latitude"], 60.11)
        self.assertIn("No fresh GPS fix", self.invoke("location --plain")[2])

    def test_location_without_any_valid_fix(self):
        self.vm.api._get_location.return_value = None
        code, out, err = self.invoke("location")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no usable GPS", err)

    def test_invalid_args(self):
        for command in ("fry 25", "fry --rear", "charge stop 80", "charge limit", "charge limit 120", "charge limit 80 85",
                        "charge stop --cached", "status --refresh", "schedule --cached heat 07:30 23",
                        "schedule heat 25:00 23", "schedule heat 10:00 20 --days xyz",
                        "schedule charge 23:00", "schedule heat off 25", "navigate 91 0",
                        "windows all", "trips 2026-02-31"):
            with self.subTest(command=command), self.assertRaises(SystemExit):
                self.invoke(command)
        self.manager.assert_not_called()

    def test_library_payloads(self):
        vm = VehicleManager(region=1, brand=1, username="test", password="test", pin="1234")
        vm.token = Token("test", "test", access_token="test", device_id="device", pin="1234",
                         control_token="test", control_token_expiry=1900000000)
        vm.vehicles = {"one": self.car}
        vm.api.session = Mock()
        post = vm.api.session.post
        post.return_value.json.return_value = {"retCode": "S", "msgId": "id"}

        def payload(command):
            args = kia.parse_args(command.split())
            post.reset_mock()
            self.assertEqual(kia.send(vm, self.car, kia.plan(args)), "id")
            post.assert_called_once()
            return post.call_args.kwargs["json"]

        for action in ("start", "stop"):
            self.assertEqual(payload("charge " + action)["action"], action)
            self.assertTrue(post.call_args.args[0].endswith("/control/charge"))
        self.assertEqual(payload("heat 30 --wheel --rear")["options"]["heating1"], 4)
        seats = payload("heat 24 --seat driver high --seat passenger low")
        self.assertEqual(seats["options"]["seatHeaterVentCMD"],
                         {"drvSeatOptCmd": 8, "astSeatOptCmd": 6})
        self.assertEqual(payload("heat 30")["tempCode"], "20H")
        fry = payload("fry")
        self.assertEqual(fry["tempCode"], "12H")
        self.assertEqual(fry["options"]["igniOnDuration"], 30)
        self.assertTrue(fry["options"]["defrost"])
        self.assertEqual(fry["options"]["heating1"], 3)
        self.assertEqual(fry["options"]["seatHeaterVentCMD"], {"drvSeatOptCmd": 8})
        for cmd in ("lock", "unlock", "lights", "horn", "valet off", "port open",
                    "navigate 60 24", "windows close", "windows open", "windows vent"):
            self.assertTrue(payload(cmd), cmd)
        self.assertEqual(payload("charge limit 70 90")["targetSOClist"],
                         [{"plugType": 0, "targetSOClevel": 90}, {"plugType": 1, "targetSOClevel": 70}])
        self.car.ev_first_departure_climate_temperature = (23, "°C")
        self.car.ev_first_departure_time = time(7, 45)
        self.car.ev_first_departure_enabled = True
        self.car.ev_first_departure_days = [1, 2]
        self.car.ev_schedule_charge_enabled = True
        self.car.ev_off_peak_start_time = time(23)
        self.car.ev_off_peak_end_time = time(6)
        body = payload("schedule heat 09:00 24 --days sat,sun --slot 2")
        self.assertEqual(body["reservChargeInfo1"]["reservInfo"]["day"], [1, 2])
        self.assertEqual(body["reservChargeInfo2"]["reservInfo"]["day"], [0, 6])
        self.assertEqual(body["reservFlag"], 1)
        body = payload("schedule charge 22:00 05:00")
        self.assertEqual(body["reservChargeInfo1"]["reservInfo"]["time"]["time"], "0745")
        self.assertEqual(body["offPeakPowerInfo"]["offPeakPowerFlag"], 2)
        self.assertEqual(payload("schedule charge off")["reservFlag"], 0)
        self.assertFalse(payload("schedule heat off")["reservChargeInfo1"]["reservChargeSet"])
