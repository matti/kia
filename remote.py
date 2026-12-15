"""Remote commands for the Kia EU adapter."""

import math
import time
from dataclasses import asdict
from datetime import UTC, datetime, time as clock
from commands import DAYS, HELSINKI, LEVELS, SEATS

from hyundai_kia_connect_api import (
    POICoord, POIInfo, WINDOW_STATE, WindowRequestOptions,
    ScheduleChargingClimateRequestOptions as Schedule,
)
from hyundai_kia_connect_api.utils import get_child_value, parse_datetime

PIN_COMMANDS = {"windows", "lights", "horn", "navigate", "valet", "port", "schedule"}


class CliError(Exception):
    """Safe to display, even if the vendor returned sensitive data."""


def setpoint(car):
    # Read this snapshot directly. The library retains the previous temperature on OFF.
    temp = get_child_value(car.data or {}, "Cabin.HVAC.Row1.Driver.Temperature")
    if temp is None and get_child_value(car.data or {}, "vehicleStatus.airTemp.value"):
        # A forced legacy update has a hex temperature, decoded by the adapter.
        temp = {"Value": car.air_temperature,
                "Unit": get_child_value(car.data, "vehicleStatus.airTemp.unit")}
    if not isinstance(temp, dict):
        return None
    try:
        value = float(temp.get("Value"))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    if temp.get("Unit") == 1:
        return round((value - 32) / 1.8, 1)
    return value if temp.get("Unit") == 0 else None


def readback(vm, car, sent):
    """Read the reported target after acknowledgement, never re-send the command."""
    for attempt in range(3):
        if attempt:
            time.sleep(3)
        try:
            vm.update_vehicle_with_cached_state(car.id)
            # Without Date the library can substitute the local clock. Keep milliseconds
            # from the compact UTC timestamp when the car replies in the same second.
            stamp = (car.data or {}).get("Date")
            if not stamp:
                continue
            if stamp[:14].isdigit() and stamp[14:15] == ".":
                updated = datetime.strptime(stamp, "%Y%m%d%H%M%S.%f").replace(tzinfo=UTC)
            else:
                updated = parse_datetime(stamp, UTC)
            if updated and sent <= updated.timestamp() <= time.time() + 1:
                target = setpoint(car)
                if target is not None:
                    return target
        except Exception:
            # Readback failure does not invalidate a successful command receipt.
            break
    return None


def schedule_options(request):
    enabled = request["start"] != "off"
    if request["action"] == "charge":
        opts = Schedule(charging_enabled=enabled)
        if enabled:
            opts.off_peak_start_time = clock.fromisoformat(request["start"])
            opts.off_peak_end_time = clock.fromisoformat(request["end"])
            opts.off_peak_charge_only_enabled = not request["prefer"]
        return opts
    slot = Schedule.DepartureOptions(enabled=enabled, climate_enabled=enabled)
    if enabled:
        slot.time = clock.fromisoformat(request["start"])
        slot.days = request["days"]
        slot.temperature = request["target"]
        slot.defrost = request["defrost"]
    return Schedule(first_departure=slot) if request["slot"] == 1 else Schedule(second_departure=slot)


def dispatch(vm, car, request):
    command = request["command"]
    action = request.get("action")
    if command == "charge":
        if action == "limit":
            return vm.set_charge_limits(car.id, request["ac"], request["dc"])
        return {"start": vm.start_charge, "stop": vm.stop_charge}[action](car.id)
    if command == "schedule":
        return vm.schedule_charging_and_climate(car.id, schedule_options(request))
    if command == "windows":
        state = {"close": WINDOW_STATE.CLOSED, "open": WINDOW_STATE.OPEN,
                 "vent": WINDOW_STATE.VENTILATION}[action]
        return vm.set_windows_state(car.id, WindowRequestOptions(
            front_left=state, front_right=state, back_left=state, back_right=state))
    if command == "navigate":
        coords = POICoord(lat=request["latitude"], lon=request["longitude"])
        return vm.set_navigation(car.id, [POIInfo(name=request["name"], coord=coords)])
    methods = {
        ("lock", None): vm.lock, ("unlock", None): vm.unlock,
        ("lights", None): vm.start_hazard_lights, ("horn", None): vm.start_hazard_lights_and_horn,
        ("valet", "on"): vm.start_valet_mode, ("valet", "off"): vm.stop_valet_mode,
        ("port", "open"): vm.open_charge_port, ("port", "close"): vm.close_charge_port,
    }
    return methods[command, action](car.id)


def recover_climate2(car):
    # This e-Soul reports Climate2 beside Schedule2 rather than inside it.
    raw = get_child_value(car.data or {}, "Green.Reservation.Departure.Climate2")
    if not isinstance(raw, dict):
        return
    if car.ev_second_departure_climate_enabled is None and raw.get("Activation") in (0, 1):
        car.ev_second_departure_climate_enabled = bool(raw["Activation"])
    if car.ev_second_departure_climate_defrost is None and raw.get("Defrost") in (0, 1):
        car.ev_second_departure_climate_defrost = bool(raw["Defrost"])
    unit = {0: "°C", 1: "°F"}.get(raw.get("TemperatureUnit"))
    if unit and car.ev_second_departure_climate_temperature is None:
        try:
            target = float(raw.get("Temperature"))
        except (ValueError, TypeError):
            return
        if math.isfinite(target):
            car.ev_second_departure_climate_temperature = (target, unit)


def settings(car):
    recover_climate2(car)
    result = {"charge_schedule": car.ev_schedule_charge_enabled,
              "off_peak_start": car.ev_off_peak_start_time, "off_peak_end": car.ev_off_peak_end_time,
              "off_peak_only": car.ev_off_peak_charge_only_enabled}
    for i, prefix in enumerate(("ev_first_departure_", "ev_second_departure_"), 1):
        for suffix in ("enabled", "time", "days", "climate_enabled", "climate_temperature",
                       "climate_temperature_unit", "climate_defrost"):
            value = getattr(car, prefix + suffix)
            if suffix == "days" and value is not None:
                value = [DAYS[d] for d in value if d in range(7)]
            result[f"departure_{i}_{suffix}"] = value
    return {k: v.strftime("%H:%M") if isinstance(v, clock) else v for k, v in result.items()}


def vehicle_point(car):
    gps = (car.data or {}).get("Location") or {}
    coords = gps.get("GeoCoord") or {}
    stamp = parse_datetime(gps.get("Date"), UTC)
    return {"latitude": coords.get("Latitude"), "longitude": coords.get("Longitude"),
            "position_updated": stamp.astimezone(HELSINKI).isoformat() if stamp else None,
            "source": "Cached vehicle GPS"}


def valid_point(point):
    lat, lon = point.get("latitude"), point.get("longitude")
    return (isinstance(lat, (float, int)) and isinstance(lon, (float, int))
            and -90 <= lat <= 90 and -180 <= lon <= 180 and (lat != 0 or lon != 0))


def request_position(vm, car):
    # This EU endpoint asks only for GPS. A full status refresh also wakes
    # the car and makes unrelated requests for driving and energy history.
    raw = vm.api._get_location(vm.token, car)
    if not isinstance(raw, dict):
        return None
    try:
        coords = raw["coord"]
        stamp = parse_datetime(raw.get("time"), UTC)
        point = {"latitude": float(coords["lat"]), "longitude": float(coords["lon"]),
                 "position_updated": stamp.astimezone(HELSINKI).isoformat() if stamp else None,
                 "source": "GPS"}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return point if valid_point(point) else None


def locate(vm, car, args):
    direct = None
    if not (args.cached or args.vehicle):
        direct = request_position(vm, car)
        if direct and direct["position_updated"]:
            age = time.time() - datetime.fromisoformat(direct["position_updated"]).timestamp()
            if -30 <= age <= 120:
                return direct | {"updated": direct["position_updated"], "fresh": True}

    candidates = []
    if direct:
        candidates.append(direct | {"source": "Last GPS fix"})
    try:
        vm.update_vehicle_with_cached_state(car.id)
    except Exception:
        if not candidates:
            raise
    else:
        candidates.append(vehicle_point(car))
        if not args.vehicle:
            candidates.append(extra_status("location", car) | {"source": "Cached position"})

    # The parking endpoint can overwrite a newer embedded GPS fix. Compare
    # point times, never the timestamp of an unrelated vehicle status change.
    def timestamp(point):
        value = point["position_updated"]
        if value:
            seconds = datetime.fromisoformat(value).timestamp()
            if seconds <= time.time() + 30:
                return seconds
        return -math.inf

    best = max(filter(valid_point, candidates), key=timestamp, default=None)
    if not best:
        raise CliError("Kia has no usable GPS position.")
    data = best | {"updated": best["position_updated"], "fresh": False}
    if not (args.cached or args.vehicle):
        data["warning"] = "No fresh GPS fix. Showing the last known position."
    return data


def extra_status(command, car):
    if command == "location":
        updated = car.location_last_updated_at
        return {"latitude": car.location_latitude, "longitude": car.location_longitude,
                "position_updated": updated.astimezone(HELSINKI).isoformat() if updated else None}
    if command == "charge":
        return {"battery_percent": car.ev_battery_percentage, "plugged_in": car.ev_battery_is_plugged_in,
                "charging": car.ev_battery_is_charging, "ac_limit_percent": car.ev_charge_limits_ac,
                "dc_limit_percent": car.ev_charge_limits_dc, "scheduled": car.ev_schedule_charge_enabled,
                "power_kw": car.ev_charging_power}
    if command == "schedule":
        return settings(car)
    fields = ["is_locked", "hood_is_open", "trunk_is_open", "steering_wheel_heater_is_on",
              "back_window_heater_is_on", "car_battery_percentage", "smart_key_battery_warning_is_on",
              "tire_pressure_all_warning_is_on", "brake_fluid_warning_is_on",
              "washer_fluid_warning_is_on", "ev_charge_limits_ac", "ev_charge_limits_dc"]
    for side in ("front_left", "front_right", "back_left", "back_right"):
        fields.extend(f"{side}_{suffix}" for suffix in ("door_is_open", "door_is_locked", "window_is_open"))
    result = {"target_celsius": setpoint(car),
              "blower_speed_level": get_child_value(car.data or {}, "Cabin.HVAC.Row1.Driver.Blower.SpeedLevel"),
              "remote_available": get_child_value(car.data or {}, "Service.ConnectedCar.RemoteControl.Available"),
              "sleep_mode": get_child_value(car.data or {}, "RemoteControl.SleepMode")}
    for field in fields:
        value = getattr(car, field)
        if (field == "is_locked" or "_is_" in field) and value in (0, 1):
            value = bool(value)
        result[field] = value
    return result


def trips(vm, car, period):
    code = period.replace("-", "")
    if len(code) == 6:
        vm.update_month_trip_info(car.id, code)
        result = car.month_trip_info
    else:
        vm.update_day_trip_info(car.id, code)
        result = car.day_trip_info
    return asdict(result) if result else {"period": period, "trips": []}
