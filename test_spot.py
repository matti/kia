"""Offline unit tests for spot electricity pricing and cheap-window scheduling."""

import io
import json
import os
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, time, timedelta
from unittest.mock import Mock, patch

from hyundai_kia_connect_api import Vehicle
from hyundai_kia_connect_api.const import ENGINE_TYPES, ORDER_STATUS

import client
import kia
import spot
from commands import HELSINKI
from dashboard import spot_dashboard
from remote import CliError

VIN = "ABCDEFGH123456789"
ENTRY = f"driver@example.org\n{VIN}\npassword\n\n"
PIN_ENTRY = f"driver@example.org\n{VIN}\npassword\n1234\n"


def make_slots(start_local, prices_by_hour):
    slots = []
    for hour_offset, price in enumerate(prices_by_hour):
        for q in range(4):
            s = start_local + timedelta(hours=hour_offset, minutes=15 * q)
            e = s + timedelta(minutes=15)
            slots.append({"start": s, "end": e, "price": float(price)})
    return slots


class SpotTest(unittest.TestCase):
    def setUp(self):
        spot._CACHE = {"at": 0.0, "slots": None}
        self.car = Vehicle(id="one", VIN=VIN, engine_type=ENGINE_TYPES.EV,
                           ccu_ccs2_protocol_support=0)
        self.car.ev_battery_percentage = 50
        self.car.ev_charge_limits_ac = 80
        self.car.ev_charge_limits_dc = 90
        self.car.ev_first_departure_enabled = True
        self.car.ev_first_departure_time = time(7, 30)
        self.car.ev_first_departure_days = [1, 2, 3, 4, 5]
        self.car.ev_first_departure_climate_temperature = (22.0, "°C")
        self.car.ev_first_departure_climate_enabled = True
        self.car.ev_first_departure_climate_defrost = False
        self.vm = Mock(pin="", vehicles={"one": self.car})
        self.vm.check_action_status.return_value = ORDER_STATUS.SUCCESS
        self.manager = self.enterContext(patch("kia.VehicleManager", return_value=self.vm))
        self.enterContext(patch("kia.time.sleep"))

    def invoke(self, *args, entry=ENTRY):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            parsed = kia.parse_args(list(args))
            code = client.render(parsed, kia.execute(parsed, io.StringIO(entry)))
        return code, out.getvalue(), err.getvalue()

    def test_parse_prices_sorts_dedups_and_normalizes(self):
        payload = {
            "prices": [
                {"price": -1.5, "startDate": "2026-12-16T23:15:00.000Z", "endDate": "2026-12-16T23:29:59.999Z"},
                {"price": 12.3, "startDate": "2026-12-16T23:00:00.000Z", "endDate": "2026-12-16T23:14:59.999Z"},
                {"price": 99.0, "startDate": "2026-12-16T23:00:00.000Z", "endDate": "2026-12-16T23:14:59.999Z"},
                {"price": "bad", "startDate": "2026-12-16T23:30:00.000Z"},
            ]
        }
        slots = spot.parse_prices(payload)
        self.assertEqual(len(slots), 2)
        self.assertEqual(slots[0]["start"].strftime("%H:%M"), "01:00")
        self.assertEqual(slots[0]["end"].strftime("%H:%M"), "01:15")
        self.assertEqual(slots[0]["price"], 99.0)
        self.assertEqual(slots[1]["price"], -1.5)
        for bad in ({}, {"prices": []}, {"prices": [{"price": True, "startDate": "2026-12-16T23:00:00.000Z"}]}):
            with self.assertRaises(CliError):
                spot.parse_prices(bad)

    def test_fetch_prices_caches_and_wraps_network_errors(self):
        raw = json.dumps({"prices": [
            {"price": 5.0, "startDate": "2026-12-16T12:00:00.000Z", "endDate": "2026-12-16T12:14:59.999Z"}
        ]}).encode()
        resp = Mock()
        resp.__enter__ = Mock(return_value=resp)
        resp.__exit__ = Mock(return_value=False)
        resp.read.return_value = raw
        now = datetime(2026, 12, 16, 12, 0, tzinfo=HELSINKI)
        with patch("spot.urllib.request.urlopen", return_value=resp) as open_url:
            first = spot.fetch_prices(now=now)
            second = spot.fetch_prices(now=now)
            self.assertEqual(first, second)
            open_url.assert_called_once()
        spot._CACHE = {"at": 0.0, "slots": None}
        with patch("spot.urllib.request.urlopen", side_effect=OSError("offline")):
            with self.assertRaises(CliError):
                spot.fetch_prices(now=now)

    def test_estimate_hours(self):
        self.assertEqual(spot.estimate_hours(80, 80), 0.0)
        self.assertEqual(spot.estimate_hours(85, 80), 0.0)
        self.assertEqual(spot.estimate_hours(50, 80, kw=3.6), 6.0)
        self.assertEqual(spot.estimate_hours(77, 80, kw=3.6), 0.75)
        self.assertEqual(spot.estimate_hours(20, 80, kw=11.0), 4.0)
        self.assertEqual(spot.estimate_hours(0, 100, kw=0.5), 23.75)

    def test_cheapest_window_negative_midnight_deadline_and_gaps(self):
        base = datetime(2026, 12, 16, 20, 0, tzinfo=HELSINKI)
        # 20:00..23:00 expensive, 23:00..03:00 cheap (01:00..02:00 negative), 03:00..08:00 higher
        prices = [15, 14, 12, 4, 2, -1, 3, 5, 10, 11, 12, 13]
        slots = make_slots(base, prices)
        now = datetime(2026, 12, 16, 20, 10, tzinfo=HELSINKI)
        win = spot.cheapest_window(slots, 4.0, now, deadline=spot.resolve_deadline("07:00", now))
        self.assertEqual((win["start_hhmm"], win["end_hhmm"]), ("23:00", "03:00"))
        self.assertEqual(win["min_snt"], -1.0)
        self.assertEqual(win["avg_snt"], 2.0)

        # Removing a slot breaks contiguity so 4h cannot cross the gap
        gapped = [s for s in slots if s["start"] != datetime(2026, 12, 17, 1, 0, tzinfo=HELSINKI)]
        win_gapped = spot.cheapest_window(gapped, 2.0, now, deadline=spot.resolve_deadline("07:00", now))
        self.assertEqual((win_gapped["start_hhmm"], win_gapped["end_hhmm"]), ("01:15", "03:15"))

        # Insufficient horizon raises CliError
        short = make_slots(base, [10, 10])
        with self.assertRaises(CliError):
            spot.cheapest_window(short, 4.0, now)

    def test_spot_cli_and_dashboard_rendering(self):
        base = datetime(2026, 12, 16, 16, 0, tzinfo=HELSINKI)
        prices = [18, 15, 12, 9, 8, 6, 4, 2, -0.5, 0.5, 1, 2, 5, 8, 12, 16, 22, 24, 19, 14, 11, 9, 8, 7]
        slots = make_slots(base, prices)
        now = datetime(2026, 12, 16, 16, 5, tzinfo=HELSINKI)
        with patch("spot.fetch_prices", return_value=slots), \
                patch("spot.datetime", wraps=datetime) as dt_mod:
            dt_mod.now.return_value = now
            with patch.dict(os.environ, KIA_COLUMNS="80", NO_COLOR=""):
                code, out, err = self.invoke("spot")
                self.assertEqual((code, err), (0, ""))
                self.assertIn("\033[", out)
                self.assertIn("Spot FI", out)
            code, plain, _ = self.invoke("spot", "--plain", "--hours", "4", "--by", "07:00")
            self.assertEqual(code, 0)
            self.assertIn("23:00 - 03:00 (4 h)", plain)
            code, raw_json, _ = self.invoke("spot", "--json", "--hours", "4", "--by", "07:00")
            self.assertEqual(code, 0)
            parsed = json.loads(raw_json)
            self.assertEqual(parsed["window"]["start_hhmm"], "23:00")
            self.assertEqual(parsed["window"]["end_hhmm"], "03:00")
        self.manager.assert_not_called()

        data = spot.report(hours=4, by="07:00", now=now, slots=slots)
        for width in (36, 48, 64, 70, 80, 120):
            rendered = re.sub(r"\033\[[0-9;]*m", "", spot_dashboard(data, width))
            self.assertLess(max(map(len, rendered.splitlines())), width)
            self.assertIn("23:00 - 03:00", rendered)

    def test_charge_cheap_dry_run_and_live(self):
        base = datetime(2026, 12, 16, 16, 0, tzinfo=HELSINKI)
        prices = [18, 15, 12, 9, 8, 6, 4, 2, 0.5, 0.5, 1, 1.5, 2, 3, 12, 16, 22, 24, 19, 14, 11, 9, 8, 7]
        slots = make_slots(base, prices)
        now = datetime(2026, 12, 16, 16, 5, tzinfo=HELSINKI)
        with patch("spot.fetch_prices", return_value=slots), \
                patch("spot.datetime", wraps=datetime) as dt_mod:
            dt_mod.now.return_value = now
            # Explicit --hours --dry-run stays offline from Kia Connect
            code, out, _ = self.invoke("charge", "cheap", "--hours", "4", "--by", "07:00", "--dry-run", "--json")
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual((data["start"], data["end"], data["hours"]), ("00:00", "04:00", 4.0))
            self.assertIn("nothing sent", data["result"])
            self.manager.assert_not_called()

            # Auto duration from battery 50% -> AC limit 80% at 3.6 kW (6.0 h)
            code, out, _ = self.invoke("charge", "cheap", "--by", "07:00", "--dry-run", "--cached", "--json")
            self.assertEqual(code, 0)
            auto_data = json.loads(out)
            self.assertEqual((auto_data["hours"], auto_data["start"], auto_data["end"]), (6.0, "23:00", "05:00"))
            self.vm.schedule_charging_and_climate.assert_not_called()

            # Already at AC limit
            self.car.ev_battery_percentage = 80
            code, _, err = self.invoke("charge", "cheap", "--by", "07:00", "--dry-run", "--cached")
            self.assertEqual(code, 1)
            self.assertIn("already at or above", err)

            # Live without PIN fails before waking car
            self.car.ev_battery_percentage = 50
            code, _, err = self.invoke("charge", "cheap", "--by", "07:00")
            self.assertEqual(code, 1)
            self.assertIn("kia pin", err)
            self.vm.schedule_charging_and_climate.assert_not_called()

            # Live with PIN calls schedule_charging_and_climate and preserves departure slot
            self.vm.pin = "1234"
            self.vm.schedule_charging_and_climate.return_value = "msg-1"
            code, out, err = self.invoke("charge", "cheap", "--by", "07:00", entry=PIN_ENTRY)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("23:00 - 05:00 (6 h)", out)
            self.assertIn("confirmed", out)
            self.vm.schedule_charging_and_climate.assert_called_once()
            opts = self.vm.schedule_charging_and_climate.call_args.args[1]
            self.assertTrue(opts.charging_enabled)
            self.assertTrue(opts.off_peak_charge_only_enabled)
            self.assertEqual((opts.off_peak_start_time, opts.off_peak_end_time), (time(23, 0), time(5, 0)))

    def test_invalid_spot_and_charge_args(self):
        for argv in (
            ("charge", "start", "--by", "07:00"),
            ("charge", "status", "--hours", "4"),
            ("charge", "limit", "80", "--kw", "11"),
            ("spot", "--hours", "0"),
            ("spot", "--hours", "24"),
            ("spot", "--kw", "50"),
            ("spot", "--by", "25:00"),
        ):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                self.invoke(*argv)
        self.manager.assert_not_called()


if __name__ == "__main__":
    unittest.main()
