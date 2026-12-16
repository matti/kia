"""Finnish spot electricity pricing and cheapest charging window planner."""

import json
import math
import time
import urllib.request
from datetime import datetime, time as clock, timedelta

from commands import HELSINKI
from remote import CliError

URL = "https://api.porssisahko.net/v2/latest-prices.json"
BATTERY_KWH = 64.0
DEFAULT_KW = 3.6
AC_EFFICIENCY = 0.90
SLOT_SECONDS = 900
MAX_WINDOW_SLOTS = 95
CACHE_TTL = 900
_CACHE = {"at": 0.0, "slots": None}


def parse_prices(payload):
    """Parse porssisahko.net v2 JSON into sorted ascending 15-minute Helsinki slots."""
    if not isinstance(payload, dict) or not isinstance(payload.get("prices"), list):
        raise CliError("Spot electricity prices are unavailable right now.")
    by_start = {}
    for entry in payload["prices"]:
        if not isinstance(entry, dict):
            continue
        raw_price = entry.get("price")
        raw_start = entry.get("startDate")
        if isinstance(raw_price, bool) or not isinstance(raw_price, (int, float)) or not isinstance(raw_start, str):
            continue
        price = float(raw_price)
        if not math.isfinite(price):
            continue
        try:
            start_utc = datetime.fromisoformat(raw_start.replace("Z", "+00:00"))
        except ValueError:
            continue
        if start_utc.tzinfo is None:
            continue
        start = start_utc.astimezone(HELSINKI)
        # Normalize :XX:59.999Z API ends to exact 15-minute boundaries for vehicle schedules.
        end = (start_utc + timedelta(minutes=15)).astimezone(HELSINKI)
        by_start[start_utc.timestamp()] = {"start": start, "end": end, "price": price}
    if not by_start:
        raise CliError("Spot electricity prices are unavailable right now.")
    return [by_start[key] for key in sorted(by_start)]


def _needs_tomorrow_refresh(slots, now):
    if now.hour < 14 or not slots:
        return False
    tomorrow_night = datetime.combine(now.date() + timedelta(days=1), clock(23, 0), HELSINKI)
    return slots[-1]["end"] < tomorrow_night


def fetch_prices(now=None, url=URL, timeout=10):
    """Fetch 15-minute spot prices with a short in-memory cache."""
    current = now or datetime.now(HELSINKI)
    cached = _CACHE["slots"]
    if cached is not None and (time.monotonic() - _CACHE["at"]) < CACHE_TTL:
        if not _needs_tomorrow_refresh(cached, current):
            return cached
    req = urllib.request.Request(url, headers={"User-Agent": "kia-cli/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read(512_000)
        slots = parse_prices(json.loads(raw))
    except CliError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CliError("Spot electricity prices are unavailable right now.") from exc
    _CACHE["at"] = time.monotonic()
    _CACHE["slots"] = slots
    return slots


def estimate_hours(battery_percent, target_percent, kw=DEFAULT_KW):
    """Estimate grid charging hours rounded up to 15-minute slots."""
    if target_percent <= battery_percent:
        return 0.0
    kwh = BATTERY_KWH * (target_percent - battery_percent) / 100.0
    grid_kwh = kwh / AC_EFFICIENCY
    quarters = min(MAX_WINDOW_SLOTS, max(1, math.ceil((grid_kwh / kw) * 4)))
    return quarters / 4


def resolve_deadline(by_text, now):
    """Resolve HH:MM to the next local occurrence strictly after now."""
    target = clock.fromisoformat(by_text)
    candidate = datetime.combine(now.date(), target, HELSINKI)
    if candidate <= now:
        candidate = datetime.combine(now.date() + timedelta(days=1), target, HELSINKI)
    return candidate


def _contiguous_runs(slots):
    runs = []
    for slot in slots:
        if runs and round(slot["start"].timestamp() - runs[-1][-1]["start"].timestamp()) == SLOT_SECONDS:
            runs[-1].append(slot)
        else:
            runs.append([slot])
    return runs


def cheapest_window(slots, hours, now, deadline=None):
    """Find the lowest-average contiguous charging window within 24 hours."""
    upper = deadline if deadline is not None else now + timedelta(hours=24)
    candidates = [s for s in slots if s["end"] > now and s["end"] <= upper]
    needed = max(1, min(MAX_WINDOW_SLOTS, math.ceil(hours * 4)))
    best = None
    best_sum = math.inf
    for run in _contiguous_runs(candidates):
        if len(run) < needed:
            continue
        window_sum = sum(s["price"] for s in run[:needed])
        if window_sum < best_sum:
            best_sum = window_sum
            best = run[:needed]
        for idx in range(1, len(run) - needed + 1):
            window_sum += run[idx + needed - 1]["price"] - run[idx - 1]["price"]
            if window_sum < best_sum:
                best_sum = window_sum
                best = run[idx:idx + needed]
    if best is None:
        avail_hours = round(len(candidates) / 4, 2)
        raise CliError(
            f"Not enough spot prices before {upper.strftime('%H:%M')} "
            f"({avail_hours:g} h available; tomorrow's prices arrive after 14:00)."
        )
    prices = [s["price"] for s in best]
    start, end = best[0]["start"], best[-1]["end"]
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "start_hhmm": start.strftime("%H:%M"),
        "end_hhmm": end.strftime("%H:%M"),
        "hours": needed / 4,
        "avg_snt": round(sum(prices) / len(prices), 2),
        "min_snt": round(min(prices), 2),
        "max_snt": round(max(prices), 2),
    }


def hourly_summary(slots, now, window=None):
    """Aggregate upcoming 24h slots into hourly averages with selection flags."""
    horizon = now + timedelta(hours=24)
    win_start = datetime.fromisoformat(window["start"]) if window else None
    win_end = datetime.fromisoformat(window["end"]) if window else None
    buckets = {}
    for slot in slots:
        if slot["end"] <= now or slot["start"] >= horizon:
            continue
        key = (slot["start"].date(), slot["start"].hour)
        buckets.setdefault(key, []).append(slot)
    rows = []
    for key in sorted(buckets):
        group = buckets[key]
        first = group[0]["start"]
        hour_start = first.replace(minute=0, second=0, microsecond=0)
        current = any(s["start"] <= now < s["end"] for s in group)
        selected = bool(
            win_start and win_end
            and any(s["start"] < win_end and s["end"] > win_start for s in group)
        )
        rows.append({
            "hour": first.hour,
            "label": f"{first.hour:02d}",
            "start": hour_start.isoformat(),
            "snt": round(sum(s["price"] for s in group) / len(group), 2),
            "current": current,
            "selected": selected,
        })
    return rows


def _deadline_warning(slots, deadline):
    if deadline is not None and (not slots or deadline - slots[-1]["end"] > timedelta(minutes=15)):
        return "Tomorrow's spot prices are usually published after 14:00. Using available prices only."
    return None


def report(hours=None, by=None, kw=DEFAULT_KW, now=None, slots=None):
    """Build a spot price report with hourly bars and the cheapest window."""
    current = now or datetime.now(HELSINKI)
    all_slots = fetch_prices(current) if slots is None else slots
    deadline = resolve_deadline(by, current) if by else None
    now_slot = next((s for s in all_slots if s["start"] <= current < s["end"]), None)
    now_snt = round(now_slot["price"], 2) if now_slot else None
    horizon = current + timedelta(hours=24)
    upcoming = [s for s in all_slots if s["end"] > current and s["start"] < horizon]

    target_hours = 4.0 if hours is None else hours
    warning = _deadline_warning(all_slots, deadline)
    window = None
    try:
        window = cheapest_window(all_slots, target_hours, current, deadline)
    except CliError:
        if hours is not None:
            raise
        avail = [s for s in upcoming if deadline is None or s["end"] <= deadline]
        if avail:
            window = cheapest_window(all_slots, len(avail) / 4, current, deadline)
            warning = warning or "Fewer than 4 hours of spot prices available."
        else:
            warning = warning or "No upcoming spot prices available for the requested window."

    est_kwh = round(window["hours"] * kw, 1) if window else None
    est_eur = round(est_kwh * window["avg_snt"] / 100.0, 2) if window else None
    if upcoming:
        up_prices = [s["price"] for s in upcoming]
        stats = {
            "min_snt": round(min(up_prices), 2),
            "avg_snt": round(sum(up_prices) / len(up_prices), 2),
            "max_snt": round(max(up_prices), 2),
        }
    else:
        stats = {"min_snt": None, "avg_snt": None, "max_snt": None}

    data = {
        "updated": current.isoformat(timespec="seconds"),
        "now_snt": now_snt,
        "kw": kw,
        "by": by,
        "window": window,
        "est_kwh": est_kwh,
        "est_eur": est_eur,
        "stats": stats,
        "hourly": hourly_summary(all_slots, current, window),
        "slots": [{"start": s["start"].isoformat(), "end": s["end"].isoformat(),
                   "snt": round(s["price"], 3)} for s in upcoming],
    }
    if warning:
        data["warning"] = warning
    return data


def plan_charge(hours=None, by=None, kw=DEFAULT_KW, battery_percent=None,
                ac_limit_percent=None, now=None, slots=None):
    """Compute the cheapest charging schedule window and cost estimate."""
    current = now or datetime.now(HELSINKI)
    all_slots = fetch_prices(current) if slots is None else slots
    deadline = resolve_deadline(by, current) if by else None
    if hours is None:
        if battery_percent is None or ac_limit_percent is None:
            raise CliError("Battery level or AC limit is unavailable. Pass --hours to schedule.")
        if battery_percent >= ac_limit_percent:
            raise CliError(
                f"Battery ({battery_percent}%) is already at or above the AC limit ({ac_limit_percent}%). "
                "Pass --hours to schedule anyway."
            )
        hours = estimate_hours(battery_percent, ac_limit_percent, kw)
        grid_kwh = round((BATTERY_KWH * (ac_limit_percent - battery_percent) / 100.0) / AC_EFFICIENCY, 1)
    else:
        grid_kwh = round(hours * kw, 1)

    window = cheapest_window(all_slots, hours, current, deadline)
    est_eur = round(grid_kwh * window["avg_snt"] / 100.0, 2)
    result = {
        "command": "charge",
        "action": "cheap",
        "start": window["start_hhmm"],
        "end": window["end_hhmm"],
        "start_iso": window["start"],
        "end_iso": window["end"],
        "hours": window["hours"],
        "kw": kw,
        "grid_kwh": grid_kwh,
        "avg_snt": window["avg_snt"],
        "min_snt": window["min_snt"],
        "max_snt": window["max_snt"],
        "est_eur": est_eur,
        "battery_percent": battery_percent,
        "ac_limit_percent": ac_limit_percent,
        "by": by,
    }
    warning = _deadline_warning(all_slots, deadline)
    if warning:
        result["warning"] = warning
    return result
