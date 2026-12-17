"""Terminal dashboard. Each pair of pixel rows occupies one line of text."""

import time
from datetime import datetime

# Side profile, front facing right. Dots leave the terminal background untouched.
CAR = (
    "....ssssssssssssssssss..............",
    "...SWWWWWWWWWWWWWWWWWWSs............",
    "...RddbbbbbbdbbbbbbbddbbSs..........",
    "...RddbbggbbdbbbggbbdddbbbSs........",
    "...RddbggbbdbbggbbbdddssbbbsS.......",
    "...RWWWWWWWWWWWWWWWWWWddWWWWWWWWS...",
    "..RRWWWssWWWWsWWssWWWWsWWWWWWWllWS..",
    "..rSSSSSSSSSSsSSSSSSSSsSSSSSSSSsss..",
    "..SSSddddSSSSsSSSSSSSSsSSSddddSSSl..",
    "..ssddSSddsssssssssssssssddSSddssl..",
    "..dddSbWSdmmmmmmmmmmmmmmmdSbWSdddd..",
    "...ddSWbSdddddddddddddddddSWbSddd...",
    "....ddssdd...............ddssdd.....",
    ".....ddddhhhhhhhhhhhhhhhhhdddd......",
)
PAINT = {
    "W": "edf8ff", "S": "b9d8e8", "s": "7392a8", "b": "345675",
    "d": "202d40", "g": "6087a3", "R": "ff515e", "r": "b42b48",
    "l": "fff1af", "m": "51dec4", "h": "192332",
}
MINT, CYAN, AMBER, CORAL = "45e4b0", "66caff", "ffbc61", "ff6579"
MUTED, RULE = "8d9db3", "405269"


def ink(text, fg=None, *, bg=None, bold=False):
    codes = ["1"] if bold else []
    for mode, color in ((38, fg), (48, bg)):
        if color:
            r, g, b = bytes.fromhex(color)
            codes.append(f"{mode};2;{r};{g};{b}")
    return f"\033[{';'.join(codes)}m{text}\033[0m" if codes else text


def car_art():
    def pixel(top, bottom):
        if top == ".":
            return ink("▄", PAINT[bottom]) if bottom != "." else " "
        if bottom == ".":
            return ink("▀", PAINT[top])
        return ink("▀", PAINT[top], bg=PAINT[bottom])

    for top, bottom in zip(CAR[::2], CAR[1::2], strict=True):
        yield "".join(pixel(a, b) for a, b in zip(top, bottom, strict=True))


def age(stamp, now):
    if not stamp:
        return "No timestamp"
    updated = datetime.fromisoformat(stamp)
    minutes = int((now - updated.timestamp()) // 60)
    if minutes < -1:
        return updated.strftime("%d %b %Y %H:%M")
    if minutes >= 1440:
        ago = f"{minutes // 1440}d ago"
    elif minutes >= 60:
        ago = f"{minutes // 60}h {minutes % 60:02}m ago"
    else:
        ago = f"{minutes}m ago" if minutes > 0 else "now"
    return f"{updated:%d %b %H:%M}  ·  {ago}"


def battery_color(percent):
    if percent is None:
        return MUTED
    if percent <= 10:
        return CORAL
    return AMBER if percent <= 20 else MINT


def gauge(percent, width):
    if percent is None:
        return ink("·" * width, MUTED)
    filled = max(0, min(width, round(width * percent / 100)))
    if 0 < percent < 100:
        filled = max(1, min(width - 1, filled))
    ramp = (MINT, "44dfc1", "48dace", "4ed6de", "59d0ef", CYAN)
    if percent <= 20:
        ramp = (battery_color(percent),)
    return "".join(ink("▊", ramp[i * len(ramp) // width]) for i in range(filled)) + ink(
        "▊" * (width - filled), RULE
    )


def detail_rows(data):
    def flag(key, on="on", off="off"):
        value = data.get(key)
        return "?" if value is None else on if value else off

    def corners(field, clear):
        sides = ("front_left", "front_right", "back_left", "back_right")
        values = [data.get(side + "_" + field) for side in sides]
        active = [name for name, value in zip(("FL", "FR", "RL", "RR"), values) if value]
        if None in values:
            active.append("?")
        return " ".join(active) or clear

    def pct(field):
        value = data.get(field)
        return "?" if value is None else f"{value}%"

    locked = corners("door_is_locked", "none")
    lock_state = flag("is_locked", "locked", "unlocked")
    if locked not in ("?", "none", "FL FR RL RR"):
        lock_state = locked
    speed = data.get("blower_speed_level")
    rows = [
        ("Door locks", lock_state),
        ("Windows open", corners("window_is_open", "none")),
        ("Doors open", corners("door_is_open", "none")),
        ("Blower level", "?" if speed is None else str(speed)),
        ("Hood", flag("hood_is_open", "open", "closed")),
        ("Trunk", flag("trunk_is_open", "open", "closed")),
        ("12 V battery", pct("car_battery_percentage")),
        ("AC / DC", pct("ev_charge_limits_ac") + " / " + pct("ev_charge_limits_dc")),
        ("Wheel heat", flag("steering_wheel_heater_is_on")),
        ("Rear defog", flag("back_window_heater_is_on")),
    ]
    for key, name in (("tire_pressure_all", "Tire pressure"), ("smart_key_battery", "Key battery"),
                      ("washer_fluid", "Washer fluid"), ("brake_fluid", "Brake fluid")):
        rows.append((name, flag(key + "_warning_is_on", "warning", "ok")))
    return rows


def _auto_hint(auto, *, compact=False):
    ns = auto.get("next_start")
    if isinstance(ns, dict) and ns.get("hhmm") and ns.get("price_snt") is not None:
        if compact:
            return f"next {ns['hhmm']} ({ns['price_snt']:.2f} snt)"
        return f"next {ns['hhmm']} at {ns['price_snt']:.2f} snt"
    need = auto.get("need_max_snt")
    if need is not None:
        return f"need <={need:g} snt"
    return ""


def format_auto_plain(auto, battery=None):
    """Format an auto-charge evaluation dict as a single plain-text line."""
    state = auto.get("state") or "unavailable"
    target = auto.get("target_percent")
    price = auto.get("price_snt")
    price_txt = f" at {price:.2f} snt/kWh" if price is not None else ""
    target_txt = f"target {target}%{price_txt}" if target is not None else price_txt.lstrip()
    hint = _auto_hint(auto)

    if state == "stopping":
        parts = []
        if battery is not None and target is not None:
            parts.append(f"{battery}% >= {target}%{price_txt}")
        elif target_txt:
            parts.append(target_txt)
        if hint:
            parts.append(hint)
        return f"stopping ({', '.join(parts)})" if parts else "stopping"
    if state in ("starting", "charging"):
        return f"{state} toward {target}%{price_txt}" if target is not None else state
    if state == "manual_charging":
        return f"manual override ({target_txt})" if target_txt else "manual override"
    if state == "manual_stopped":
        return f"manual stop ({target_txt})" if target_txt else "manual stop"
    if state in ("paused", "waiting"):
        parts = [p for p in (target_txt, hint) if p]
        return f"{state} ({', '.join(parts)})" if parts else state
    if state == "away":
        return "away from home"
    if state in ("unplugged", "cooldown"):
        return f"{state} ({target_txt})" if target_txt else state
    if state == "at_cap":
        cap = auto.get("max_target_percent")
        return f"at max target ({cap}%)" if cap is not None else "at max target"
    return auto.get("reason") or "unavailable"


def auto_line(auto, width, battery=None):
    """Render a semantic auto-charge status row fitting within width visible chars."""
    state = auto.get("state") or "unavailable"
    if state in ("stopping", "starting"):
        dot_char, color = "●", AMBER
    elif state == "charging":
        dot_char, color = "●", MINT
    elif state in ("paused", "waiting", "manual_charging"):
        dot_char, color = "●", CYAN
    else:
        dot_char, color = "○", MUTED

    labels = {
        "manual_charging": "manual override",
        "manual_stopped": "manual stop",
        "away": "away from home",
        "at_cap": "at max target",
    }
    label = labels.get(state, state)
    target = auto.get("target_percent")
    price = auto.get("price_snt")
    wide = width >= 60

    detail = ""
    if wide:
        price_txt = f" at {price:.2f} snt" if price is not None else ""
        target_txt = f"target {target}%{price_txt}" if target is not None else price_txt.lstrip()
        hint = _auto_hint(auto, compact=True)
        if state == "stopping":
            parts = []
            if battery is not None and target is not None:
                parts.append(f"{battery}% >= {target}%{price_txt}")
            elif target_txt:
                parts.append(target_txt)
            if hint:
                parts.append(hint)
            detail = " · ".join(parts)
        elif state in ("starting", "charging"):
            detail = f"toward {target}%{price_txt}" if target is not None else ""
        elif state in ("paused", "waiting"):
            detail = " · ".join(p for p in (target_txt, hint) if p)
        elif state in ("manual_charging", "manual_stopped", "unplugged", "cooldown"):
            detail = target_txt
        elif state == "at_cap" and auto.get("max_target_percent") is not None:
            detail = f"max {auto['max_target_percent']}%"
        elif state == "unavailable":
            detail = auto.get("reason") or ""
    else:
        ns = auto.get("next_start")
        short_target = f"{target}% @ {price:.1f} snt" if target is not None and price is not None else ""
        if state == "stopping":
            detail = short_target
        elif state in ("paused", "waiting"):
            if isinstance(ns, dict) and ns.get("hhmm"):
                detail = f"next {ns['hhmm']}"
            elif auto.get("need_max_snt") is not None:
                detail = f"need <={auto['need_max_snt']:g} snt"
            else:
                detail = short_target
        elif state in ("starting", "charging", "manual_charging"):
            detail = short_target
        elif state == "at_cap" and auto.get("max_target_percent") is not None:
            detail = f"max {auto['max_target_percent']}%"

    head_plain = f"{dot_char} Auto {label}"
    if len(head_plain) > width:
        label = label[:max(1, width - len(f"{dot_char} Auto ") - 1)].rstrip() + "…"
        detail = ""
    elif detail:
        avail = width - len(head_plain) - 3
        if avail >= 4:
            if len(detail) > avail:
                detail = detail[:avail - 1].rstrip(" ·,(") + "…"
        else:
            detail = ""

    head = f"{ink(dot_char, color)} Auto {ink(label, color, bold=(dot_char == '●'))}"
    return head + ink(" · " + detail, MUTED) if detail else head


def format_duration(minutes):
    """Format positive minute count as '45m' or '1h 10m'."""
    if minutes is None or isinstance(minutes, bool) or minutes <= 0:
        return None
    hours, mins = divmod(int(minutes), 60)
    if hours and mins:
        return f"{hours}h {mins:02d}m"
    return f"{hours}h" if hours else f"{mins}m"


def format_power(kw, source=None, *, verbose=False):
    """Format charging power in kW with '~' for estimated sources."""
    if kw is None:
        return None
    prefix = "" if source == "car" else "~"
    base = f"{prefix}{kw:.1f} kW"
    if verbose and source in ("rate", "eta"):
        return f"{base} (from {'rate' if source == 'rate' else 'ETA'})"
    return base


def charge_meta_line(data, panel, stopping=False):
    """Render the charging power and remaining time line below the battery gauge."""
    if data.get("charging") is not True:
        return ""
    power_kw = data.get("power_kw")
    remain = data.get("charge_remain_min")
    dur = format_duration(remain)
    if power_kw is None and dur is None:
        return ""
    left_plain = format_power(power_kw, data.get("power_source")) or "Charging"
    target = data.get("charge_target_percent")
    right_plain = ""
    if dur:
        right_plain = f"{dur} to {target}%" if target is not None else dur
        if len(left_plain) + 1 + len(right_plain) > panel:
            right_plain = dur
        if len(left_plain) + 1 + len(right_plain) > panel:
            right_plain = ""
    if len(left_plain) > panel:
        left_plain = left_plain[:max(1, panel - 1)] + "…"
    left_styled = ink(left_plain, AMBER if stopping else MINT, bold=True)
    if not right_plain:
        return left_styled
    pad = " " * (panel - len(left_plain) - len(right_plain))
    return left_styled + pad + ink(right_plain, MUTED)


def dashboard(data, columns, now=None, cached=False):
    wide = columns >= 70
    width = 66 if wide else min(columns - 4, 42)
    panel = 28 if wide else width
    stamp = age(data["updated"], now if now is not None else time.time())
    name = ink(" KIA ", "102233", bg=MINT, bold=True) + ink(" e-Soul", bold=True)
    mode = "Cached" if cached else "Live"
    label = mode + "  " + stamp
    if width >= len(label) + 14:
        header = [name + ink(label.rjust(width - 12), MUTED)]
    else:
        header = [name + ink("  " + mode, MUTED), ink(stamp, MUTED)]
    line = ink("─" * width, RULE)
    percent = data["battery_percent"]
    battery = "?" if percent is None else f"{percent:g}%"
    distance = data["range_km"]
    remaining = "?" if distance is None else f"{distance:.0f} km"
    km = data["km"]
    odometer = "?" if km is None else f"{km:,.1f} km".replace(",", " ")
    target = data.get("target_celsius")
    climate = "?" if target is None else f"{target:g} °C"
    auto = data.get("auto")
    auto_active = isinstance(auto, dict) and bool(auto.get("enabled"))
    stopping = auto_active and auto.get("state") == "stopping" and bool(data.get("charging"))
    tone = battery_color(percent)
    stats = [
        ink("BATTERY" + "RANGE".rjust(panel - 7), MUTED),
        ink(battery, tone, bold=True) + ink(remaining.rjust(panel - len(battery)), CYAN, bold=True),
        gauge(percent, panel),
        charge_meta_line(data, panel, stopping=stopping),
        ink("Odometer", MUTED) + ink(odometer.rjust(panel - 8), bold=True),
        ink("Cabin target", MUTED) + ink(climate.rjust(panel - 12), AMBER, bold=True),
    ]
    if wide:
        stats = [car + "  " + row for car, row in zip(car_art(), ["", *stats], strict=True)]

    signals = []
    for key, name, yes, no, color in (
        ("charging", "Charging", "on", "off", MINT),
        ("plugged_in", "Cable", "in", "out", MINT),
        ("blower_on", "Blower", "on", "off", CYAN),
        ("defrost_on", "Defrost", "on", "off", AMBER),
    ):
        value = data[key]
        sig_color = AMBER if (key == "charging" and value and stopping) else color
        state = "?" if value is None else yes if value else no
        dot = ink("●", sig_color) if value else ink("○", MUTED)
        text = f"{dot} {name} " + ink(state, sig_color if value else MUTED, bold=bool(value))
        signals.append((text, len(name) + 3 + len(state)))
    if wide:
        gap, extra = divmod(width - sum(n for _, n in signals), 3)
        footer = ["".join(item + " " * (gap + (j < extra))
                          for j, (item, _) in enumerate(signals[:-1])) + signals[-1][0]]
    else:
        footer = [left + " " * (width // 2 + 1 - n) + right
                  for (left, n), (right, _) in zip(signals[::2], signals[1::2])]
    if auto_active:
        footer.append(auto_line(auto, width, data.get("battery_percent")))
    rows = [*header, line, *stats, line, *footer, line]
    details = detail_rows(data)
    step = 2 if wide else 1
    size = 31 if wide else width
    for index in range(0, len(details), step):
        cells = []
        for key, value in details[index:index + step]:
            color = CORAL if value == "warning" else AMBER if value in ("open", "unlocked") else None
            cells.append(ink(key, MUTED) + ink(value.rjust(size - len(key)), color))
        rows.append("    ".join(cells))
    return "\n" + "\n".join("  " + row.rstrip() for row in rows) + "\n"


def _spot_color(slot):
    if slot.get("selected"):
        return MINT
    if slot.get("current"):
        return CYAN
    price = slot["snt"]
    if price >= 20:
        return CORAL
    return AMBER if price >= 10 else MUTED


def spot_dashboard(data, columns):
    width = 66 if columns >= 70 else min(columns - 4, 42)
    line = ink("─" * width, RULE)
    name = ink(" KIA ", "102233", bg=MINT, bold=True) + ink(" Spot FI", bold=True)
    now_snt = data.get("now_snt")
    now_text = "Now  ?" if now_snt is None else f"Now  {now_snt:.2f} snt/kWh"
    if width >= len(now_text) + 15:
        header = [name + ink(now_text.rjust(width - 13), CYAN, bold=True)]
    else:
        header = [name, ink(now_text, CYAN, bold=True)]

    rows = [*header, line]
    hourly = data.get("hourly") or []
    if hourly:
        height = 6
        step = 2 if len(hourly) * 2 <= width else 1
        chart_w = len(hourly) * step
        prices = [h["snt"] for h in hourly]
        lo, hi = min(prices), max(prices)
        span = hi - lo or 1.0
        levels = [
            max(1, min(height * 8, round((h["snt"] - lo) / span * (height * 8 - 1)) + 1))
            for h in hourly
        ]
        blocks = " ▁▂▃▄▅▆▇█"
        for row_idx in range(height - 1, -1, -1):
            cells = []
            for h, level in zip(hourly, levels):
                fill = max(0, min(8, level - row_idx * 8))
                glyph = blocks[fill] * step
                cells.append(ink(glyph, _spot_color(h)) if fill else " " * step)
            rows.append("".join(cells))
        ticks = [" "] * chart_w
        every = 3 if step == 2 else 6
        for idx, h in enumerate(hourly):
            pos = idx * step
            if idx % every == 0 and pos + 2 <= chart_w and ticks[pos] == " " and ticks[pos + 1] == " ":
                if pos == 0 or ticks[pos - 1] == " ":
                    ticks[pos], ticks[pos + 1] = h["label"][0], h["label"][1]
        rows.append(ink("".join(ticks).rstrip(), MUTED))
        rows.append(line)

    win = data.get("window")
    stats = data.get("stats") or {}
    summary = []
    if win:
        summary.append(("Cheapest window", f"{win['start_hhmm']} - {win['end_hhmm']} ({win['hours']:g} h)", MINT))
        summary.append(("Window avg", f"{win['avg_snt']:.2f} snt/kWh", MINT))
        summary.append(("Est. cost", f"~{data['est_kwh']:g} kWh at {data['kw']:g} kW  ·  {data['est_eur']:.2f} €", None))
    else:
        summary.append(("Cheapest window", "unavailable", AMBER))
    if stats.get("min_snt") is not None:
        summary.append(("24h min/avg/max", f"{stats['min_snt']:.2f} / {stats['avg_snt']:.2f} / {stats['max_snt']:.2f} snt", None))
    for key, value, color in summary:
        if len(key) + 1 + len(value) <= width:
            rows.append(ink(key, MUTED) + ink(value.rjust(width - len(key)), color, bold=(color == MINT)))
        else:
            rows.append(ink(key, MUTED))
            rows.append(ink(value[:width], color, bold=(color == MINT)))
    return "\n" + "\n".join("  " + row.rstrip() for row in rows) + "\n"
