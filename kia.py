"""Server operations for an explicitly selected EV."""

import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from hyundai_kia_connect_api import ClimateRequestOptions, Token, VehicleManager
from hyundai_kia_connect_api.const import ENGINE_TYPES, ORDER_STATUS
from hyundai_kia_connect_api.exceptions import AuthenticationError, AuthenticationRedirectError

from commands import parse_args, plan
import remote
from remote import CliError


def load_session(path, owner):
    try:
        data = json.loads(path.read_text())
        if (data["owner"] == owner and data["access_token"] and data["device_id"]
                and isinstance(data.get("valid_until"), str)):
            token = Token.from_dict(dict(data, username="", password=""))
            if token.valid_until.timestamp() > time.time() + 30:
                return token
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        pass
    return None


def save_session(path, owner, token):
    # Persist only the short-lived access grant, never a password, PIN or refresh token.
    data = dict(owner=owner, access_token=token.access_token, device_id=token.device_id,
                valid_until=token.valid_until.isoformat())
    temp = path.with_suffix(".tmp")
    with temp.open("w") as out:
        os.fchmod(out.fileno(), 0o600)
        json.dump(data, out)
    temp.replace(path)


def connect(stream):
    fields = stream.read().splitlines()
    if len(fields) != 4:
        raise CliError("Missing or incomplete keyring entry. Run kia setup.")
    account, vin, password, pin = fields
    if not account or not password or not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        raise CliError("Invalid keyring entry. Run kia setup.")
    session = Path(os.environ["KIA_SESSION"]) if os.getenv("KIA_SESSION") else None
    owner = hashlib.sha256(f"{account}\0{vin}".encode()).hexdigest()
    token = load_session(session, owner) if session else None
    if token:
        token.username, token.password, token.pin = account, password, pin
    vm = VehicleManager(region=1, brand=1, username=account, password=password,
                        pin=pin, language="fi", token=token)
    try:
        vm.check_and_refresh_token()
    except AuthenticationError:
        if not token or vm.token is not token:
            raise
        # A cached grant was revoked before expiry. Reconnect before any control request.
        session.unlink(missing_ok=True)
        vm.token = None
        vm.check_and_refresh_token()
    if session and vm.token is not token:
        save_session(session, owner, vm.token)
    matches = [v for v in vm.vehicles.values() if (v.VIN or "").upper() == vin]
    if len(matches) != 1 or not matches[0].enabled:
        raise CliError("Expected one enabled vehicle with the configured VIN. Check kia setup.")
    return vm, matches[0]


def kilometres(value, unit):
    if value is None or unit not in ("km", "mi"):
        return None
    return round(float(value) * (1.609344 if unit == "mi" else 1), 3)


def snapshot(car, command):
    km = kilometres(car.odometer, car.odometer_unit)
    updated = car.last_updated_at
    data = {
        "km": km,
        "updated": updated.astimezone(ZoneInfo("Europe/Helsinki")).isoformat() if updated else None,
    }
    if command == "km":
        if km is None:
            raise CliError("The Kia cache has no odometer reading with a known unit.")
        return data
    if command != "status":
        return {"updated": data["updated"]} | remote.extra_status(command, car)
    blower = car.air_control_is_on
    return data | remote.extra_status("status", car) | {
        "battery_percent": car.ev_battery_percentage,
        "range_km": kilometres(car.ev_driving_range, car.ev_driving_range_unit),
        "plugged_in": car.ev_battery_is_plugged_in,
        "charging": car.ev_battery_is_charging,
        "blower_on": None if blower is None else bool(blower),
        "defrost_on": car.defrost_is_on,
    }


def _timestamp(data):
    stamp = data.get("updated")
    return datetime.fromisoformat(stamp).timestamp() if stamp else None


def fetch_state(vm, car, command, cached=False):
    if cached:
        vm.update_vehicle_with_cached_state(car.id)
        return snapshot(car, command)
    vm.force_refresh_vehicle_state(car.id)
    if car.ccu_ccs2_protocol_support:
        return snapshot(car, command)
    # Legacy EU force refresh returns /status without odometer or CCS2-only fields
    # while updating /ccs2/carstatus/latest with the new snapshot.
    forced = (None if command == "km" and kilometres(car.odometer, car.odometer_unit) is None
              else snapshot(car, command))
    # Clear the monotonic guard so a stale /latest snapshot cannot hide behind forced's timestamp.
    car._last_updated_at = None
    try:
        vm.update_vehicle_with_cached_state(car.id)
    except Exception:
        if forced is not None:
            return forced
        raise
    latest = snapshot(car, command)
    if forced is None:
        return latest
    t_forced, t_latest = _timestamp(forced), _timestamp(latest)
    if t_forced is not None and (t_latest is None or t_latest < t_forced):
        if forced.get("km") is None and latest.get("km") is not None:
            forced["km"] = latest["km"]
        return forced
    return latest


def send(vm, car, request):
    if car.engine_type != ENGINE_TYPES.EV:
        raise CliError("Remote control requires a verified electric vehicle.")
    if (car.ccu_ccs2_protocol_support or request["command"] in remote.PIN_COMMANDS) and not vm.pin:
        raise CliError("This operation requires a remote PIN. Run kia pin.")
    if request["command"] == "heat":
        heating = {(False, False): 0, (False, True): 2, (True, False): 3, (True, True): 4}
        options = ClimateRequestOptions(
            set_temp=request["celsius"], duration=request["minutes"],
            defrost=request["defrost"], climate=True,
            heating=heating[request["wheel"], request["rear"]],
        )
        return vm.start_climate(car.id, options)
    if request["command"] == "stop":
        return vm.stop_climate(car.id)
    return remote.dispatch(vm, car, request)


def confirm(vm, car, action_id):
    # A new command may take a few seconds to appear in the notification list.
    if action_id:
        for attempt in range(7):
            if attempt:
                time.sleep(5)
            state = vm.check_action_status(car.id, action_id)
            if state == ORDER_STATUS.SUCCESS:
                return "confirmed"
            if state == ORDER_STATUS.FAILED:
                return "rejected"
            if state == ORDER_STATUS.TIMEOUT:
                break
    return "unconfirmed"


def execute(args, stream, database=None, auto_path=None, rate_path=None):
    """Validate the selected vehicle, execute once, return a structured result."""
    controlling = False
    try:
        if args.command == "spot":
            import spot
            return {"code": 0, "data": spot.report(hours=args.hours, by=args.by, kw=args.kw)}
        if args.command == "charge" and args.action == "cheap":
            import spot
            if args.dry_run and args.hours is not None:
                return {"code": 0, "data": spot.plan_charge(
                    hours=args.hours, by=args.by, kw=args.kw) | {"result": "dry run, nothing sent"}}
            vm, car = connect(stream)
            if not args.dry_run and not vm.pin:
                raise CliError("This operation requires a remote PIN. Run kia pin.")
            state = fetch_state(vm, car, "charge", cached=args.cached)
            planned = spot.plan_charge(
                hours=args.hours, by=args.by, kw=args.kw,
                battery_percent=state["battery_percent"],
                ac_limit_percent=state["ac_limit_percent"],
            )
            if args.dry_run:
                return {"code": 0, "data": planned | {"result": "dry run, nothing sent"}}
            remote.recover_climate2(car)
            if "°F" in (car.ev_first_departure_climate_temperature_unit,
                       car.ev_second_departure_climate_temperature_unit):
                raise CliError("The scheduled climate unit must be Celsius.")
            controlling = True
            schedule_req = {"command": "schedule", "action": "charge",
                            "start": planned["start"], "end": planned["end"], "prefer": False}
            action_id = send(vm, car, schedule_req)
            result = confirm(vm, car, action_id)
            return {"code": {"confirmed": 0, "rejected": 1, "unconfirmed": 3}[result],
                    "data": planned | {"result": result}}
        if getattr(args, "dry_run", False):
            return {"code": 0, "data": plan(args) | {"result": "dry run, nothing sent"}}
        vm, car = connect(stream)
        if args.command == "trips":
            data = remote.trips(vm, car, args.period)
            reply = {"code": 0, "data": data}
            if database is not None and data.get("trip_list"):
                import parking
                try:
                    parking.enrich(database, data, args.period, car, vm.api.data_timezone)
                except (OSError, parking.sqlite3.Error, ValueError, TypeError, KeyError, OverflowError):
                    reply["warning"] = "Parking history unavailable, showing Kia trip data only."
            return reply
        if args.command == "location":
            return {"code": 0, "data": remote.locate(vm, car, args)}
        if (args.command in ("km", "status")
                or (args.command == "charge" and args.action == "status")
                or (args.command == "schedule" and not args.action)):
            data = fetch_state(vm, car, args.command, cached=getattr(args, "cached", False))
            if args.command == "status" or (args.command == "charge" and args.action == "status"):
                import chargerate
                rate_obs = {
                    "charging": data.get("charging"),
                    "battery_percent": data.get("battery_percent"),
                    "updated": data.get("updated"),
                    "power_kw": car.ev_charging_power,
                    "remain_min": car.ev_estimated_current_charge_duration,
                    "ac_limit_percent": car.ev_charge_limits_ac,
                    "dc_limit_percent": car.ev_charge_limits_dc,
                    "est_fast_min": car.ev_estimated_fast_charge_duration,
                    "est_std_min": car.ev_estimated_station_charge_duration,
                }
                data |= chargerate.record_and_estimate(rate_path, rate_obs)
                if auto_path is not None:
                    import autocharge
                    auto = autocharge.evaluate_car(car, auto_path, status_data=data)
                    if auto is not None:
                        data["auto"] = auto
            return {"code": 0, "data": data}
        request = plan(args)
        if args.command == "schedule" and vm.pin:
            # The combined Kia endpoint also writes the unchanged schedule slots.
            vm.force_refresh_vehicle_state(car.id)
            if not car.ccu_ccs2_protocol_support:
                vm.update_vehicle_with_cached_state(car.id)
            remote.recover_climate2(car)
            if "°F" in (car.ev_first_departure_climate_temperature_unit,
                       car.ev_second_departure_climate_temperature_unit):
                raise CliError("The scheduled climate unit must be Celsius.")
        controlling = True
        sent = time.time()
        action_id = send(vm, car, request)
        result = confirm(vm, car, action_id)
        if args.command == "heat" and result == "confirmed":
            request["reported_celsius"] = remote.readback(vm, car, sent)
        return {"code": {"confirmed": 0, "rejected": 1, "unconfirmed": 3}[result],
                "data": request | {"result": result}}
    except CliError as exc:
        return {"code": 1, "error": str(exc)}
    except Exception as exc:
        if isinstance(exc, AuthenticationRedirectError) and not controlling:
            return {"code": 1, "error": "Kia returned to sign-in. No command sent. Try kia status later."}
        # Never pass vendor exceptions, credentials or coordinates to logs.
        error = f"Kia Connect request failed ({type(exc).__name__})."
        if controlling:
            return {"code": 3, "error": error + " Outcome unknown. Check Kia App before retrying."}
        return {"code": 1, "error": error}
