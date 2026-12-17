"""Estimate EV charging power from observed SoC progress and remaining charge time."""

import json
import math
import os
from datetime import datetime
from pathlib import Path

STATE_PATH = Path("/data/charge_rate.json")
BATTERY_KWH = 64.0
MAX_GAP_S = 5400
WINDOW_S = 1800
MAX_SESSION_SPAN_S = 7200
MIN_KW = 0.5
MAX_KW = 250.0


def load_points(path=STATE_PATH):
    """Read stored charging progress points; return [] on missing or invalid file."""
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(raw, dict) or not isinstance(raw.get("points"), list):
        return []
    return _clean_points(raw["points"])


def save_points(path, points):
    """Atomically write charging progress points with 0o600 permissions."""
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = target.with_suffix(".tmp")
        with temp.open("w") as out:
            os.fchmod(out.fileno(), 0o600)
            json.dump({"points": points}, out)
        temp.replace(target)
    except OSError:
        pass


def _clean_points(points):
    cleaned = []
    for point in points:
        if not isinstance(point, dict):
            continue
        ts = point.get("ts")
        soc = point.get("soc")
        if (isinstance(ts, (int, float)) and not isinstance(ts, bool) and math.isfinite(ts)
                and isinstance(soc, int) and not isinstance(soc, bool)):
            cleaned.append({"ts": float(ts), "soc": soc})
    return cleaned


def parse_ts(updated):
    """Convert an ISO timestamp string or numeric epoch to Unix float seconds."""
    if isinstance(updated, (int, float)) and not isinstance(updated, bool) and math.isfinite(updated):
        return float(updated)
    if not isinstance(updated, str) or not updated:
        return None
    try:
        return datetime.fromisoformat(updated).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def update_points(points, ts, soc, charging):
    """Pure state transition updating the active charging session's SoC points."""
    if charging is not True:
        return []
    cleaned = _clean_points(points)
    if ts is None or soc is None or isinstance(soc, bool) or not isinstance(soc, int):
        return cleaned
    ts_f = float(ts)
    if cleaned:
        last = cleaned[-1]
        if ts_f <= last["ts"]:
            return cleaned
        if soc < last["soc"] or ts_f - last["ts"] > MAX_GAP_S:
            cleaned = [{"ts": ts_f, "soc": soc}]
        elif soc > last["soc"]:
            cleaned.append({"ts": ts_f, "soc": soc})
    else:
        cleaned = [{"ts": ts_f, "soc": soc}]

    cutoff = ts_f - MAX_SESSION_SPAN_S
    if len(cleaned) > 1:
        kept = [p for p in cleaned if p["ts"] >= cutoff]
        cleaned = kept if kept else [cleaned[-1]]
    return cleaned


def estimate_from_points(points, battery_kwh=BATTERY_KWH):
    """Estimate charging power (kW) from stored SoC/timestamp progress points."""
    if len(points) < 2:
        return None
    end = points[-1]

    def qualifies(start):
        dsoc = end["soc"] - start["soc"]
        dt = end["ts"] - start["ts"]
        return (dsoc >= 2 and dt >= 600) or (dsoc >= 3 and dt >= 120)

    candidates = (
        [p for p in points[1:-1] if end["ts"] - p["ts"] <= WINDOW_S and qualifies(p)],
        [p for p in points[:-1] if end["ts"] - p["ts"] <= WINDOW_S and qualifies(p)],
        [p for p in points[1:-1] if qualifies(p)],
        [p for p in points[:-1] if qualifies(p)],
    )
    start = next((group[0] for group in candidates if group), None)
    if start is None:
        return None
    hours = (end["ts"] - start["ts"]) / 3600.0
    if hours <= 0:
        return None
    kw = ((end["soc"] - start["soc"]) / 100.0 * battery_kwh) / hours
    return round(kw, 1) if MIN_KW <= kw <= MAX_KW else None


def estimate_from_eta(soc, remain_min, ac_limit, dc_limit=None,
                      est_fast=None, est_std=None, battery_kwh=BATTERY_KWH):
    """Fallback average power (kW) and target SoC from remaining charge duration."""
    if (ac_limit is not None and dc_limit is not None and ac_limit != dc_limit
            and est_fast is not None and est_std is not None and remain_min is not None):
        target = dc_limit if abs(remain_min - est_fast) < abs(remain_min - est_std) else ac_limit
    else:
        target = ac_limit if ac_limit is not None else dc_limit

    if soc is None or remain_min is None or remain_min < 5 or target is None or target - soc < 3:
        return None, target
    kw = ((target - soc) / 100.0 * battery_kwh) / (remain_min / 60.0)
    return (round(kw, 1), target) if MIN_KW <= kw <= MAX_KW else (None, target)


def record_sample(path, obs):
    """Persist an observation sample for background charging-rate tracking."""
    if path is None:
        return
    points = load_points(path)
    new_points = update_points(
        points,
        parse_ts(obs.get("updated")),
        obs.get("battery_percent"),
        obs.get("charging"),
    )
    if new_points != points:
        save_points(path, new_points)


def record_and_estimate(path, obs):
    """Update session history and return charging power (kW) and ETA metadata."""
    points = load_points(path) if path is not None else []
    new_points = update_points(
        points,
        parse_ts(obs.get("updated")),
        obs.get("battery_percent"),
        obs.get("charging"),
    )
    if path is not None and new_points != points:
        save_points(path, new_points)

    if obs.get("charging") is not True:
        return {
            "power_kw": None,
            "power_source": None,
            "charge_remain_min": None,
            "charge_target_percent": None,
        }

    raw_remain = obs.get("remain_min")
    remain_min = (int(raw_remain)
                  if isinstance(raw_remain, (int, float)) and not isinstance(raw_remain, bool) and raw_remain > 0
                  else None)
    eta_kw, target = estimate_from_eta(
        obs.get("battery_percent"),
        remain_min,
        obs.get("ac_limit_percent"),
        obs.get("dc_limit_percent"),
        obs.get("est_fast_min"),
        obs.get("est_std_min"),
    )

    raw_power = obs.get("power_kw")
    power_kw, power_source = None, None
    if (isinstance(raw_power, (int, float)) and not isinstance(raw_power, bool)
            and math.isfinite(raw_power) and MIN_KW <= float(raw_power) <= MAX_KW):
        power_kw, power_source = round(float(raw_power), 1), "car"
    else:
        rate_kw = estimate_from_points(new_points)
        if rate_kw is not None:
            power_kw, power_source = rate_kw, "rate"
        elif eta_kw is not None:
            power_kw, power_source = eta_kw, "eta"

    return {
        "power_kw": power_kw,
        "power_source": power_source,
        "charge_remain_min": remain_min,
        "charge_target_percent": target,
    }
