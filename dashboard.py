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
    tone = battery_color(percent)
    stats = [
        ink("BATTERY" + "RANGE".rjust(panel - 7), MUTED),
        ink(battery, tone, bold=True) + ink(remaining.rjust(panel - len(battery)), CYAN, bold=True),
        gauge(percent, panel),
        "",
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
        state = "?" if value is None else yes if value else no
        dot = ink("●", color) if value else ink("○", MUTED)
        text = f"{dot} {name} " + ink(state, color if value else MUTED, bold=bool(value))
        signals.append((text, len(name) + 3 + len(state)))
    if wide:
        gap, extra = divmod(width - sum(n for _, n in signals), 3)
        footer = ["".join(item + " " * (gap + (j < extra))
                          for j, (item, _) in enumerate(signals[:-1])) + signals[-1][0]]
    else:
        footer = [left + " " * (width // 2 + 1 - n) + right
                  for (left, n), (right, _) in zip(signals[::2], signals[1::2])]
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
