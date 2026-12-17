import io
import json
import os
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from hyundai_kia_connect_api import Token, Vehicle, VehicleManager
from hyundai_kia_connect_api.const import ENGINE_TYPES, ORDER_STATUS

import kia
import client
from dashboard import AMBER, CAR, age, dashboard, format_auto_plain, gauge

VIN = "ABCDEFGH123456789"
ENTRY = f"driver@example.org\n{VIN}\npassword with spaces\n\n"


class CliTest(unittest.TestCase):
    def setUp(self):
        self.car = Vehicle(id="one", VIN=VIN, engine_type=ENGINE_TYPES.EV,
                           ccu_ccs2_protocol_support=0)
        self.vm = Mock(pin="", vehicles={"one": self.car, "two": Vehicle(id="two")})
        self.vm.check_action_status.return_value = ORDER_STATUS.SUCCESS
        self.manager = self.enterContext(patch("kia.VehicleManager", return_value=self.vm))
        self.enterContext(patch("kia.time.sleep"))

    def invoke(self, *args, entry=ENTRY):
        output, error = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            args = kia.parse_args(args)
            code = client.render(args, kia.execute(args, io.StringIO(entry)))
        self.assertNotIn(VIN, output.getvalue() + error.getvalue())
        self.assertNotIn("password with spaces", output.getvalue() + error.getvalue())
        return code, output.getvalue(), error.getvalue()

    def test_preview_offline(self):
        for command in [("heat", "22,5", "--defrost"), ("heat", "stop")]:
            code, out, _ = self.invoke(*command, "--dry-run", entry="")
            self.assertEqual(code, 0)
            self.assertIn("nothing sent", out)
        self.manager.assert_not_called()

    def test_bad_args_never_connect(self):
        for args in [("heat",), ("heat", "23.1"), ("heat", "nan"), ("heat", "32"),
                     ("heat", "13.5"), ("heat", "23", "--minutes", "0"),
                     ("heat", "stop", "--defrost"), ("heat", "stop", "--minutes", "5"),
                     ("stop",), ("heat", "22", "--dry")]:
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.invoke(*args)
        self.manager.assert_not_called()

    def test_missing_credentials(self):
        self.assertEqual(self.invoke("status", entry="")[0], 1)
        self.manager.assert_not_called()

    def test_no_fallback_to_another_car(self):
        self.vm.vehicles = {"two": Vehicle(id="two", VIN="X" * 17)}
        self.assertEqual(self.invoke("heat", "23")[0], 1)
        self.vm.start_climate.assert_not_called()

    def test_disabled_or_duplicate_vehicle(self):
        self.car.enabled = False
        self.assertEqual(self.invoke("heat", "stop")[0], 1)
        self.car.enabled = True
        self.vm.vehicles["two"].VIN = VIN
        self.assertEqual(self.invoke("heat", "stop")[0], 1)
        self.vm.stop_climate.assert_not_called()

    def test_ev_and_pin_check(self):
        self.car.engine_type = ENGINE_TYPES.ICE
        self.assertEqual(self.invoke("heat", "22")[0], 1)
        self.car.engine_type = ENGINE_TYPES.EV
        self.car.ccu_ccs2_protocol_support = 1
        self.assertEqual(self.invoke("heat", "22")[0], 1)
        self.vm.start_climate.assert_not_called()

    def test_live_and_cached_reads(self):
        self.car.odometer = (100, "mi")
        self.car.ev_battery_percentage = 0
        self.car.air_control_is_on = 3
        code, out, _ = self.invoke("status", "--cached", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["km"], 160.934)
        self.assertIs(data["blower_on"], True)
        self.assertEqual(data["battery_percent"], 0)
        self.assertIsNone(data["defrost_on"])
        self.vm.update_vehicle_with_cached_state.assert_called_once_with("one")
        self.vm.force_refresh_vehicle_state.assert_not_called()
        self.assertEqual(self.invoke("km", "--cached")[1], "160.934\n")
        self.vm.force_refresh_vehicle_state.assert_not_called()

        self.vm.update_vehicle_with_cached_state.reset_mock()
        def forced_without_km(_):
            self.car.odometer = (None, None)
            self.car.ev_battery_percentage = 80
        def cached_with_km(_):
            self.car.odometer = (100, "mi")
        self.vm.force_refresh_vehicle_state.side_effect = forced_without_km
        self.vm.update_vehicle_with_cached_state.side_effect = cached_with_km
        code, out, _ = self.invoke("status", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["km"], 160.934)
        self.vm.force_refresh_vehicle_state.assert_called_once_with("one")
        self.vm.update_vehicle_with_cached_state.assert_called_once_with("one")
        self.assertEqual(self.invoke("km")[1], "160.934\n")

        self.vm.force_refresh_vehicle_state.reset_mock()
        self.vm.update_vehicle_with_cached_state.reset_mock()
        self.car.ccu_ccs2_protocol_support = 1
        self.assertEqual(self.invoke("status", "--json")[0], 0)
        self.vm.force_refresh_vehicle_state.assert_called_once_with("one")
        self.vm.update_vehicle_with_cached_state.assert_not_called()
        self.vm.start_climate.assert_not_called()
        self.vm.stop_climate.assert_not_called()

    def test_legacy_refresh_merge_and_fallback(self):
        t_new = datetime(2026, 12, 16, 14, 0, tzinfo=UTC)
        t_old = datetime(2026, 12, 16, 13, 0, tzinfo=UTC)
        def set_forced(_):
            self.car.last_updated_at = t_new
            self.car.odometer = (None, None)
            self.car.ev_battery_percentage = 77
        def set_older_cached(_):
            self.car.last_updated_at = t_old
            self.car.odometer = (52489.4, "km")
            self.car.ev_battery_percentage = 70
        self.vm.force_refresh_vehicle_state.side_effect = set_forced
        self.vm.update_vehicle_with_cached_state.side_effect = set_older_cached
        data = json.loads(self.invoke("status", "--json")[1])
        self.assertEqual(data["battery_percent"], 77)
        self.assertEqual(data["km"], 52489.4)
        self.assertEqual(datetime.fromisoformat(data["updated"]), t_new)

        self.vm.update_vehicle_with_cached_state.side_effect = RuntimeError("private")
        data = json.loads(self.invoke("status", "--json")[1])
        self.assertEqual(data["battery_percent"], 77)
        self.assertIsNone(data["km"])

    def test_unavailable_km(self):
        self.assertEqual(self.invoke("km")[0], 1)
        self.car.odometer = (42, None)
        self.assertEqual(self.invoke("km")[0], 1)

    def test_confirmation_does_not_resend(self):
        self.vm.check_action_status.side_effect = [
            ORDER_STATUS.UNKNOWN, ORDER_STATUS.PENDING, ORDER_STATUS.SUCCESS,
        ]
        code, out, _ = self.invoke("heat", "23.5", "--defrost", "--minutes", "10")
        self.assertEqual(code, 0)
        self.assertIn("confirmed", out)
        self.vm.start_climate.assert_called_once()
        car_id, options = self.vm.start_climate.call_args.args
        self.assertEqual((car_id, options.set_temp, options.defrost, options.duration),
                         ("one", 23.5, True, 10))
        self.vm.stop_climate.assert_not_called()

    def test_fry_shortcut(self):
        code, out, _ = self.invoke("fry")
        self.assertEqual(code, 0)
        self.assertIn(
            "Requested 23 °C for 30 min with windshield defrost, steering wheel heat, rear window heat (confirmed)",
            out,
        )
        self.vm.start_climate.assert_called_once()
        car_id, options = self.vm.start_climate.call_args.args
        self.assertEqual(
            (car_id, options.set_temp, options.duration, options.defrost, options.heating),
            ("one", 23.0, 30, True, 4),
        )

    def test_rejected_stop(self):
        self.vm.check_action_status.return_value = ORDER_STATUS.FAILED
        self.assertEqual(self.invoke("heat", "stop")[0], 1)
        self.vm.stop_climate.assert_called_once_with("one")
        self.vm.start_climate.assert_not_called()

    def test_unknown_outcome(self):
        for state in [ORDER_STATUS.PENDING, ORDER_STATUS.TIMEOUT, ORDER_STATUS.UNKNOWN]:
            self.vm.check_action_status.return_value = state
            self.assertEqual(self.invoke("heat", "stop")[0], 3)
        self.vm.stop_climate.return_value = None
        self.assertEqual(self.invoke("heat", "stop")[0], 3)

    def test_error_redaction(self):
        self.vm.start_climate.side_effect = RuntimeError(ENTRY)
        self.assertEqual(self.invoke("heat", "23")[0], 3)
        self.vm.check_and_refresh_token.side_effect = RuntimeError(ENTRY)
        self.assertEqual(self.invoke("status")[0], 1)

    def test_signin_redirect_never_sends_heat(self):
        self.vm.check_and_refresh_token.side_effect = kia.AuthenticationRedirectError(ENTRY)
        code, _, error = self.invoke("heat", "25")
        self.assertEqual(code, 1)
        self.assertIn("No command sent", error)
        self.vm.check_and_refresh_token.assert_called_once()
        self.vm.start_climate.assert_not_called()

    def test_session_reuse_and_expiry(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "session"
        self.enterContext(patch.dict(os.environ, KIA_SESSION=str(path)))
        self.vm.token = Token("driver@example.org", "password with spaces", pin="9881",
                              access_token="grant", device_id="device", refresh_token="refresh",
                              valid_until=datetime.now(UTC) + timedelta(minutes=5))
        self.assertEqual(self.invoke("status")[0], 0)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(set(json.loads(path.read_text())),
                         {"owner", "device_id", "access_token", "valid_until"})
        self.assertIsNone(kia.load_session(path, "other"))
        self.invoke("status")
        self.assertEqual(self.manager.call_args.kwargs["token"].access_token, "grant")
        self.vm.token.valid_until = datetime.now(UTC) - timedelta(minutes=1)
        kia.save_session(path, "owner", self.vm.token)
        self.assertIsNone(kia.load_session(path, "owner"))
        path.write_text("{")
        self.assertIsNone(kia.load_session(path, "owner"))

    def test_dashboard_only_for_interactive_status(self):
        with patch.dict(os.environ, KIA_COLUMNS="80", NO_COLOR=""):
            live_out = self.invoke("status")[1]
            self.assertIn("\033[", live_out)
            self.assertIn("Live", live_out)
            cached_out = self.invoke("status", "--cached")[1]
            self.assertIn("Cached", cached_out)
            plain_out = self.invoke("status", "--plain")[1]
            self.assertNotIn("\033[", plain_out)
            self.assertIn("live status", plain_out)
            self.assertIn("cached status", self.invoke("status", "--cached", "--plain")[1])
            self.assertIsNone(json.loads(self.invoke("status", "--json")[1])["plugged_in"])
        with patch.dict(os.environ, KIA_COLUMNS="80", NO_COLOR="1"):
            self.assertNotIn("\033[", self.invoke("status")[1])
            self.assertIn("\033[", self.invoke("status", "--color")[1])
        with patch.dict(os.environ, KIA_COLUMNS="0"):
            self.assertNotIn("\033[", self.invoke("status")[1])

    def test_layout_and_cable_state(self):
        self.car.odometer = (42424.2, "km")
        self.car.ev_battery_is_charging = False
        self.car.ev_battery_percentage = 75
        self.car.ev_driving_range = (291, "km")
        self.car.last_updated_at = datetime(2026, 12, 15, 7, 40, tzinfo=UTC)
        data = kia.snapshot(self.car, "status")
        now = self.car.last_updated_at.timestamp() + 3900
        self.assertIn("1h 05m ago", age(data["updated"], now))
        self.assertEqual({len(row) for row in CAR}, {36})
        for width in (36, 38, 48, 69, 70, 80, 120):
            output = dashboard(data, width, now)
            plain = re.sub(r"\033\[[0-9;]*m", "", output)
            self.assertLess(max(map(len, plain.splitlines())), width)
            self.assertEqual("▀" in plain, width >= 70)
            for value in ("Live", "75%", "291 km", "42 424.2 km", "Cable ?", "Charging off"):
                self.assertIn(value, plain)
        self.assertIn("Cached", re.sub(r"\033\[[0-9;]*m", "", dashboard(data, 80, now, cached=True)))

    def test_gauge_boundaries(self):
        self.assertEqual(gauge(None, 28).count("·"), 28)
        self.assertIn("255;101;121", gauge(5, 28))
        for percent in (0, 1, 25, 99, 100):
            self.assertEqual(gauge(percent, 28).count("▊"), 28)

    def test_dashboard_auto_states_and_plain_display(self):
        self.car.odometer = (52537.8, "km")
        self.car.ev_battery_is_charging = True
        self.car.ev_battery_is_plugged_in = True
        self.car.ev_battery_percentage = 60
        self.car.ev_driving_range = (230, "km")
        self.car.last_updated_at = datetime(2026, 12, 16, 21, 5, tzinfo=UTC)
        base = kia.snapshot(self.car, "status")
        now = self.car.last_updated_at.timestamp() + 60

        cases = [
            {
                "enabled": True, "state": "stopping", "action": "stop", "reason": "stopping",
                "price_snt": 10.8, "target_percent": 30, "max_target_percent": 80,
                "at_home": True, "paused_by_auto": False, "manual_override": None,
                "need_max_snt": 6.0, "next_start": None,
            },
            {
                "enabled": True, "state": "paused", "action": "noop", "reason": "waiting",
                "price_snt": 10.8, "target_percent": 30, "max_target_percent": 80,
                "at_home": True, "paused_by_auto": True, "manual_override": None,
                "need_max_snt": 6.0, "next_start": {"at": "2026-12-17T02:00:00+02:00", "hhmm": "02:00", "price_snt": 4.5, "target_percent": 70},
            },
            {
                "enabled": True, "state": "paused", "action": "noop", "reason": "waiting",
                "price_snt": 10.8, "target_percent": 30, "max_target_percent": 80,
                "at_home": True, "paused_by_auto": True, "manual_override": None,
                "need_max_snt": 6.0, "next_start": None,
            },
            {
                "enabled": True, "state": "charging", "action": "noop", "reason": "charging",
                "price_snt": 2.1, "target_percent": 80, "max_target_percent": 80,
                "at_home": True, "paused_by_auto": False, "manual_override": None,
                "need_max_snt": 3.0, "next_start": None,
            },
            {
                "enabled": True, "state": "manual_charging", "action": "noop", "reason": "manual",
                "price_snt": 10.8, "target_percent": 30, "max_target_percent": 80,
                "at_home": True, "paused_by_auto": False, "manual_override": "charging",
                "need_max_snt": 6.0, "next_start": None,
            },
            {
                "enabled": True, "state": "away", "action": "noop", "reason": "away from home",
                "price_snt": 10.8, "target_percent": 30, "max_target_percent": 80,
                "at_home": False, "paused_by_auto": False, "manual_override": None,
                "need_max_snt": 6.0, "next_start": None,
            },
            {
                "enabled": True, "state": "unplugged", "action": "noop", "reason": "cable unplugged",
                "price_snt": 10.8, "target_percent": 30, "max_target_percent": 80,
                "at_home": True, "paused_by_auto": False, "manual_override": None,
                "need_max_snt": 6.0, "next_start": None,
            },
            {
                "enabled": True, "state": "at_cap", "action": "noop", "reason": "at cap",
                "price_snt": 10.8, "target_percent": 30, "max_target_percent": 80,
                "at_home": True, "paused_by_auto": False, "manual_override": None,
                "need_max_snt": None, "next_start": None,
            },
        ]
        amber_rgb = ";".join(str(x) for x in bytes.fromhex(AMBER))
        for auto in cases:
            data = dict(base, charging=(auto["state"] in ("stopping", "charging", "manual_charging")), auto=auto)
            for width in (36, 38, 48, 69, 70, 80, 120):
                rendered = dashboard(data, width, now)
                plain = re.sub(r"\033\[[0-9;]*m", "", rendered)
                self.assertLess(max(map(len, plain.splitlines())), width)
                self.assertIn("Auto ", plain)
                if auto["state"] == "stopping" and width >= 70:
                    self.assertIn(f"38;2;{amber_rgb}m●", rendered)

        plain_text = format_auto_plain(cases[0], 60)
        self.assertEqual(plain_text, "stopping (60% >= 30% at 10.80 snt/kWh, need <=6 snt)")

        for cmd_args, payload in (
            (["status", "--plain"], dict(base, auto=cases[0])),
            (["charge"], {"updated": base["updated"], "battery_percent": 60, "plugged_in": True,
                          "charging": False, "auto": cases[1]}),
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                client.display(kia.parse_args(cmd_args), payload)
            out = buf.getvalue()
            self.assertIn("Auto charge", out)
            self.assertNotIn("{'enabled'", out)

    def test_dashboard_and_cli_charging_power_and_eta(self):
        self.car.odometer = (52552.5, "km")
        self.car.ev_battery_is_charging = True
        self.car.ev_battery_is_plugged_in = True
        self.car.ev_battery_percentage = 67
        self.car.ev_driving_range = (255, "km")
        self.car.last_updated_at = datetime(2026, 12, 17, 9, 28, tzinfo=UTC)
        base = kia.snapshot(self.car, "status")
        now = self.car.last_updated_at.timestamp() + 60

        variants = [
            dict(base, power_kw=9.1, power_source="rate", charge_remain_min=70, charge_target_percent=80),
            dict(base, power_kw=None, power_source=None, charge_remain_min=65, charge_target_percent=80),
            dict(base, power_kw=11.0, power_source="car", charge_remain_min=45, charge_target_percent=80),
            dict(base, power_kw=9.1, power_source="rate", charge_remain_min=65, charge_target_percent=80,
                 auto={"enabled": True, "state": "stopping", "action": "stop", "price_snt": 10.8,
                       "target_percent": 30, "max_target_percent": 80, "need_max_snt": 6.0, "next_start": None}),
        ]
        for payload in variants:
            expected_left = "Charging"
            if payload["power_kw"] is not None:
                expected_left = ("~" if payload["power_source"] != "car" else "") + f"{payload['power_kw']:.1f} kW"
            for width in (36, 38, 48, 69, 70, 80, 120):
                rendered = dashboard(payload, width, now)
                plain = re.sub(r"\033\[[0-9;]*m", "", rendered)
                self.assertLess(max(map(len, plain.splitlines())), width)
                self.assertIn(expected_left, plain)
                if payload["charge_remain_min"] == 70:
                    self.assertIn("1h 10m to 80%", plain)
                elif payload["charge_remain_min"] == 65:
                    self.assertIn("1h 05m to 80%", plain)

        buf = io.StringIO()
        with redirect_stdout(buf):
            client.display(kia.parse_args(["status", "--plain"]), variants[0])
        plain_status = buf.getvalue()
        self.assertIn("~9.1 kW (from rate)", plain_status)
        self.assertIn("1h 10m to 80%", plain_status)

        charge_buf = io.StringIO()
        charge_payload = {
            "updated": base["updated"], "battery_percent": 67, "plugged_in": True,
            "charging": True, "ac_limit_percent": 80, "dc_limit_percent": 80,
            "scheduled": False, "power_kw": 9.1, "power_source": "rate",
            "charge_remain_min": 65, "charge_target_percent": 80,
        }
        with redirect_stdout(charge_buf):
            client.display(kia.parse_args(["charge"]), charge_payload)
        charge_out = charge_buf.getvalue()
        self.assertIn("~9.1 kW (from rate)", charge_out)
        self.assertIn("Time remaining  1h 05m to 80%", charge_out)
        self.assertNotIn("Power source", charge_out)
        self.assertNotIn("Charge target percent", charge_out)

    def test_real_library_legacy_ev_payloads(self):
        # Exercise the actual EU serializer, replacing its HTTP transport.
        vm = VehicleManager(region=1, brand=1, username="test", password="test",
                            pin="", language="fi")
        vm.token = Token("test", "test", access_token="test")
        vm.vehicles = {"one": self.car}
        vm.api.session = Mock()
        post = vm.api.session.post
        post.return_value.json.return_value = {"retCode": "S", "msgId": "id"}
        args = kia.parse_args(["heat", "23", "--defrost"])
        self.assertEqual(kia.send(vm, self.car, kia.plan(args)), "id")
        post.assert_called_once()
        self.assertTrue(post.call_args.args[0].endswith("/vehicles/one/control/temperature"))
        body = post.call_args.kwargs["json"]
        self.assertEqual((body["action"], body["tempCode"], body["unit"]),
                         ("start", "12H", "C"))
        self.assertEqual(body["options"]["igniOnDuration"], 5)
        self.assertTrue(body["options"]["defrost"])
        self.assertEqual(kia.send(vm, self.car, {"command": "stop"}), "id")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args.kwargs["json"]["action"], "stop")


if __name__ == "__main__":
    unittest.main()
