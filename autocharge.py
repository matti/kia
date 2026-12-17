"""24/7 spot-price bracket auto-charging controller for kiad."""

import json
import math
import os
import time
from datetime import datetime
from pathlib import Path

import kia
import remote
import spot
from commands import HELSINKI
from remote import CliError

STATE_PATH = Path("/data/auto.json")
INTERVAL = 300
DEFAULT_RADIUS_M = 200
HYSTERESIS = 2
COOLDOWN_S = 600
DEFAULT_BRACKETS = [
    {"max_snt": 3.0, "target_percent": 80},
    {"max_snt": 6.0, "target_percent": 70},
    {"max_snt": 10.0, "target_percent": 50},
    {"max_snt": 15.0, "target_percent": 30},
]


def default_store():
    return {
        "config": {
            "enabled": False,
            "home": None,
            "brackets": [dict(b) for b in DEFAULT_BRACKETS],
            "hysteresis": HYSTERESIS,
            "cooldown_s": COOLDOWN_S,
        },
        "state": {
            "paused_by_auto": False,
            "manual_override": None,
            "last_action": None,
            "last_action_at": None,
            "last_failed_updated": None,
            "last_check_at": None,
            "last_decision": None,
            "last_price_snt": None,
            "last_target": None,
        },
    }


def load_store(path=STATE_PATH):
    base = default_store()
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError, TypeError):
        return base
    if not isinstance(raw, dict):
        return base
    cfg = raw.get("config")
    if isinstance(cfg, dict):
        base["config"]["enabled"] = bool(cfg.get("enabled", False))
        home = cfg.get("home")
        if isinstance(home, dict) and isinstance(home.get("lat"), (int, float)) and isinstance(home.get("lon"), (int, float)):
            base["config"]["home"] = {
                "lat": float(home["lat"]),
                "lon": float(home["lon"]),
                "radius_m": int(home.get("radius_m", DEFAULT_RADIUS_M)),
            }
        brackets = cfg.get("brackets")
        if isinstance(brackets, list) and brackets:
            valid = [
                {"max_snt": float(b["max_snt"]), "target_percent": int(b["target_percent"])}
                for b in brackets
                if isinstance(b, dict) and isinstance(b.get("max_snt"), (int, float))
                and isinstance(b.get("target_percent"), int)
            ]
            if valid:
                base["config"]["brackets"] = sorted(valid, key=lambda b: b["max_snt"])
        if isinstance(cfg.get("hysteresis"), int):
            base["config"]["hysteresis"] = cfg["hysteresis"]
        if isinstance(cfg.get("cooldown_s"), (int, float)):
            base["config"]["cooldown_s"] = int(cfg["cooldown_s"])
    st = raw.get("state")
    if isinstance(st, dict):
        for key in base["state"]:
            if key in st:
                base["state"][key] = st[key]
    return base


def save_store(path, store):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_suffix(".tmp")
    with temp.open("w") as out:
        os.fchmod(out.fileno(), 0o600)
        json.dump(store, out)
    temp.replace(path)


def is_enabled(path=STATE_PATH):
    return load_store(path)["config"]["enabled"]


def parse_brackets(items):
    """Parse PRICE:PERCENT tokens into a sorted ascending bracket list."""
    if not items:
        raise CliError("Provide at least one PRICE:PERCENT bracket, e.g. 3:80 10:50.")
    seen = set()
    parsed = []
    for item in items:
        if ":" not in item:
            raise CliError(f"Invalid bracket '{item}'. Use PRICE:PERCENT, e.g. 3:80.")
        raw_price, raw_pct = item.split(":", 1)
        try:
            price = float(raw_price.replace(",", "."))
            pct = int(raw_pct)
        except ValueError:
            raise CliError(f"Invalid bracket '{item}'. Use PRICE:PERCENT, e.g. 3:80.") from None
        if not math.isfinite(price) or not -50 <= price <= 500 or not 10 <= pct <= 100:
            raise CliError(f"Bracket '{item}' out of range (-50..500 snt, 10..100%).")
        if price in seen:
            raise CliError(f"Duplicate price threshold {price:g} snt/kWh.")
        seen.add(price)
        parsed.append({"max_snt": price, "target_percent": pct})
    return sorted(parsed, key=lambda b: b["max_snt"])


def target_for_price(brackets, price_snt):
    return max((b["target_percent"] for b in brackets if price_snt <= b["max_snt"]), default=0)


def max_target_limit(brackets):
    max_t = max((b["target_percent"] for b in brackets), default=80)
    return max(50, min(100, ((max_t + 9) // 10) * 10))


def distance_m(lat1, lon1, lat2, lon2):
    """Great-circle distance in metres."""
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def decide(config, state, car_obs, price_snt, now_ts, *, evaluate_disabled=False):
    """Pure state machine returning (action, reason, new_state)."""
    new_state = dict(state)
    if not config.get("enabled") and not evaluate_disabled:
        return "noop", "disabled", new_state
    if price_snt is None:
        return "noop", "spot price unavailable", new_state

    target = target_for_price(config["brackets"], price_snt)
    new_state["last_price_snt"] = round(price_snt, 2)
    new_state["last_target"] = target

    home = config.get("home")
    if home:
        lat, lon = car_obs.get("lat"), car_obs.get("lon")
        if lat is None or lon is None:
            return "noop", "location unknown", new_state
        dist = distance_m(home["lat"], home["lon"], lat, lon)
        if dist > home["radius_m"]:
            new_state["paused_by_auto"] = False
            new_state["manual_override"] = None
            new_state["last_failed_updated"] = None
            return "noop", f"away from home ({round(dist)} m)", new_state

    charging = car_obs.get("charging")
    if new_state.get("manual_override") == "charging" and charging is False:
        new_state["manual_override"] = None
    elif new_state.get("manual_override") == "stopped" and charging is True:
        new_state["manual_override"] = None

    battery = car_obs.get("battery_percent")
    plugged = car_obs.get("plugged_in")
    updated = car_obs.get("updated")
    if battery is None:
        return "noop", "battery unknown", new_state

    if charging is True:
        if new_state.get("manual_override") == "charging":
            return "noop", "manual charge override active", new_state
        if battery >= target:
            return "stop", f"stopping charge (battery {battery}% >= target {target}% at {price_snt:.2f} snt/kWh)", new_state
        return "noop", f"charging toward {target}% at {price_snt:.2f} snt/kWh", new_state

    if charging is not False:
        return "noop", "charging state unknown", new_state

    if new_state.get("manual_override") == "stopped":
        return "noop", "manual stop override active", new_state

    hyst = config.get("hysteresis", HYSTERESIS)
    if target == 0 or battery > target - hyst:
        return "noop", f"waiting (battery {battery}%, target {target}% at {price_snt:.2f} snt/kWh)", new_state

    if plugged is False:
        new_state["paused_by_auto"] = False
        return "noop", "cable unplugged", new_state

    cooldown = config.get("cooldown_s", COOLDOWN_S)
    last_action_at = new_state.get("last_action_at")
    if last_action_at is not None and now_ts - last_action_at < cooldown:
        return "noop", "cooldown active", new_state

    if (plugged is None and not new_state.get("paused_by_auto")
            and updated is not None and new_state.get("last_failed_updated") == updated):
        return "noop", "waiting for cable or vehicle update", new_state

    return "start", f"starting charge ({battery}% -> {target}% at {price_snt:.2f} snt/kWh)", new_state


def _best_cached_coords(car):
    candidates = [remote.vehicle_point(car), remote.extra_status("location", car)]
    valid = [p for p in candidates if remote.valid_point(p)]
    if not valid:
        return None, None
    def stamp(pt):
        val = pt.get("position_updated")
        return datetime.fromisoformat(val).timestamp() if val else -math.inf
    best = max(valid, key=stamp)
    return best["latitude"], best["longitude"]


def snapshot_obs(car, overrides=None):
    """Build an observation dict from car fields and optional status overrides."""
    lat, lon = _best_cached_coords(car)
    updated = car.last_updated_at
    obs = {
        "battery_percent": car.ev_battery_percentage,
        "charging": car.ev_battery_is_charging,
        "plugged_in": car.ev_battery_is_plugged_in,
        "ac_limit_percent": car.ev_charge_limits_ac,
        "dc_limit_percent": car.ev_charge_limits_dc,
        "charge_schedule": car.ev_schedule_charge_enabled,
        "updated": updated.astimezone(HELSINKI).isoformat() if updated else None,
        "lat": lat,
        "lon": lon,
    }
    if overrides:
        for key in ("battery_percent", "charging", "plugged_in", "updated"):
            if overrides.get(key) is not None:
                obs[key] = overrides[key]
    return obs


def observe_cached(vm, car):
    """Read cached vehicle state and coordinates without waking the car."""
    vm.update_vehicle_with_cached_state(car.id)
    return snapshot_obs(car)


def max_price_to_start(brackets, battery, hysteresis=HYSTERESIS):
    """Return highest bracket max_snt that would start charging, or None if at/above cap."""
    if battery is None:
        return None
    need = battery + hysteresis
    qualifying = [b["max_snt"] for b in brackets if b["target_percent"] >= need]
    return max(qualifying) if qualifying else None


def upcoming_slots(now=None):
    """Fetch upcoming 15-minute spot slots, returning None when offline."""
    current = now or datetime.now(HELSINKI)
    try:
        return spot.fetch_prices(current)
    except CliError:
        return None


def next_charge_slot(brackets, battery, hysteresis, slots, now):
    """Return the earliest future spot slot whose target meets battery + hysteresis."""
    if battery is None or not slots:
        return None
    need = battery + hysteresis
    for slot in slots:
        if slot["start"] <= now:
            continue
        target = target_for_price(brackets, slot["price"])
        if target >= need:
            fmt = "%a %H:%M" if (slot["start"] - now).total_seconds() >= 86400 else "%H:%M"
            return {
                "at": slot["start"].isoformat(),
                "hhmm": slot["start"].strftime(fmt),
                "price_snt": round(slot["price"], 2),
                "target_percent": target,
            }
    return None


def classify_state(config, state, obs, action, reason, price_snt, at_home, need_max_snt):
    """Classify the current auto-charge status into a semantic state code."""
    if action == "stop":
        return "stopping"
    if action == "start":
        return "starting"
    if price_snt is None:
        return "unavailable"
    if at_home is False:
        return "away"
    if config.get("home") and at_home is None:
        return "unavailable"
    if obs.get("battery_percent") is None or obs.get("charging") is None:
        return "unavailable"
    if obs["charging"] is True:
        return "manual_charging" if state.get("manual_override") == "charging" else "charging"
    if state.get("manual_override") == "stopped":
        return "manual_stopped"
    if obs.get("plugged_in") is False:
        return "unplugged"
    if reason == "cooldown active":
        return "cooldown"
    if reason == "waiting for cable or vehicle update":
        return "waiting"
    if need_max_snt is None:
        return "at_cap"
    if state.get("paused_by_auto"):
        return "paused"
    return "waiting"


def evaluate_car(car, path=STATE_PATH, status_data=None, now=None):
    """Read-only auto-charge evaluation for status output; never mutates state or sends controls."""
    store = load_store(path)
    cfg, st = store["config"], store["state"]
    if not cfg["enabled"]:
        return None
    current = now or datetime.now(HELSINKI)
    price_snt = current_spot_price(current)
    obs = snapshot_obs(car, status_data)
    action, reason, new_state = decide(cfg, st, obs, price_snt, current.timestamp())

    home = cfg.get("home")
    at_home = None
    if home and obs["lat"] is not None and obs["lon"] is not None:
        at_home = distance_m(home["lat"], home["lon"], obs["lat"], obs["lon"]) <= home["radius_m"]

    hyst = cfg.get("hysteresis", HYSTERESIS)
    need_max_snt = max_price_to_start(cfg["brackets"], obs.get("battery_percent"), hyst)
    state_code = classify_state(cfg, new_state, obs, action, reason, price_snt, at_home, need_max_snt)

    next_start = None
    if need_max_snt is not None and state_code in ("paused", "waiting", "stopping", "unplugged"):
        slots = upcoming_slots(current)
        if slots:
            next_start = next_charge_slot(cfg["brackets"], obs.get("battery_percent"), hyst, slots, current)

    return {
        "enabled": True,
        "state": state_code,
        "action": action,
        "reason": reason,
        "price_snt": price_snt,
        "target_percent": new_state.get("last_target"),
        "max_target_percent": max((b["target_percent"] for b in cfg["brackets"]), default=0),
        "at_home": at_home,
        "paused_by_auto": bool(new_state.get("paused_by_auto")),
        "manual_override": new_state.get("manual_override"),
        "need_max_snt": need_max_snt,
        "next_start": next_start,
    }


def record_manual(path, action):
    """Track explicit charge start/stop commands so auto-charging respects them."""
    if not is_enabled(path):
        return
    store = load_store(path)
    if action == "start":
        store["state"]["manual_override"] = "charging"
        store["state"]["paused_by_auto"] = False
    elif action == "stop":
        store["state"]["manual_override"] = "stopped"
    save_store(path, store)


def current_spot_price(now=None):
    current = now or datetime.now(HELSINKI)
    try:
        slots = spot.fetch_prices(current)
    except CliError:
        return None
    slot = next((s for s in slots if s["start"] <= current < s["end"]), None)
    return round(slot["price"], 2) if slot else None


def status_summary(path=STATE_PATH, now=None):
    store = load_store(path)
    cfg, st = store["config"], store["state"]
    price_snt = current_spot_price(now)
    target = target_for_price(cfg["brackets"], price_snt) if price_snt is not None else st.get("last_target")
    home = cfg.get("home")
    return {
        "enabled": cfg["enabled"],
        "home_configured": bool(home),
        "radius_m": home["radius_m"] if home else DEFAULT_RADIUS_M,
        "brackets": cfg["brackets"],
        "price_snt": price_snt,
        "target_percent": target,
        "decision": st.get("last_decision") or ("enabled" if cfg["enabled"] else "disabled"),
        "paused_by_auto": st.get("paused_by_auto", False),
        "manual_override": st.get("manual_override"),
        "last_action": st.get("last_action"),
        "last_check_at": st.get("last_check_at"),
    }


def run_cycle(stream, path=STATE_PATH, *, dry_run=False, force_eval=False, now=None, rate_path=None):
    """Evaluate brackets against spot price and cached car state, acting if enabled."""
    current = now or datetime.now(HELSINKI)
    now_ts = current.timestamp()
    store = load_store(path)
    cfg, st = store["config"], store["state"]
    if not cfg["enabled"] and not force_eval:
        return status_summary(path, current) | {"action": "noop", "reason": "disabled"}

    price_snt = current_spot_price(current)
    vm, car = kia.connect(stream)
    obs = observe_cached(vm, car)
    if not dry_run and rate_path is not None:
        import chargerate
        chargerate.record_sample(rate_path, obs)
    action, reason, new_state = decide(cfg, st, obs, price_snt, now_ts, evaluate_disabled=force_eval)

    home = cfg.get("home")
    dist_m = None
    at_home = None
    if home and obs["lat"] is not None and obs["lon"] is not None:
        dist_m = round(distance_m(home["lat"], home["lon"], obs["lat"], obs["lon"]))
        at_home = dist_m <= home["radius_m"]

    summary = {
        "enabled": cfg["enabled"],
        "action": action,
        "reason": reason,
        "price_snt": price_snt,
        "target_percent": new_state.get("last_target"),
        "battery_percent": obs["battery_percent"],
        "charging": obs["charging"],
        "at_home": at_home,
        "distance_m": dist_m,
        "home_configured": bool(home),
        "radius_m": home["radius_m"] if home else DEFAULT_RADIUS_M,
        "brackets": cfg["brackets"],
        "paused_by_auto": new_state.get("paused_by_auto", False),
        "manual_override": new_state.get("manual_override"),
    }
    if obs.get("charge_schedule"):
        summary["warning"] = "Car off-peak schedule is active and may block auto-charging. Disable with 'kia schedule charge off'."

    if dry_run:
        return summary | {"result": "dry run, nothing sent"}

    new_state["last_check_at"] = current.isoformat(timespec="seconds")
    new_state["last_decision"] = reason
    if action == "noop":
        store["state"] = new_state
        save_store(path, store)
        return summary

    if action == "stop":
        action_id = kia.send(vm, car, {"command": "charge", "action": "stop"})
        result = kia.confirm(vm, car, action_id)
        if result == "confirmed":
            new_state["paused_by_auto"] = True
            new_state["last_action"] = "stop"
            new_state["last_action_at"] = now_ts
            new_state["last_failed_updated"] = None
        store["state"] = new_state
        save_store(path, store)
        return summary | {"result": result}

    # action == "start"
    cap = max_target_limit(cfg["brackets"])
    try:
        if obs["ac_limit_percent"] is not None and obs["ac_limit_percent"] != cap:
            limit_id = kia.send(vm, car, {
                "command": "charge", "action": "limit",
                "ac": cap, "dc": obs["dc_limit_percent"] or cap,
            })
            kia.confirm(vm, car, limit_id)
        action_id = kia.send(vm, car, {"command": "charge", "action": "start"})
        result = kia.confirm(vm, car, action_id)
    except Exception:
        result = "rejected"

    if result == "confirmed":
        new_state["paused_by_auto"] = False
        new_state["last_action"] = "start"
        new_state["last_action_at"] = now_ts
        new_state["last_failed_updated"] = None
    else:
        new_state["paused_by_auto"] = False
        new_state["last_action"] = "start_failed"
        new_state["last_action_at"] = now_ts
        new_state["last_failed_updated"] = obs["updated"]
    store["state"] = new_state
    save_store(path, store)
    return summary | {"result": result}
