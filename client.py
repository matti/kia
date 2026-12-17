"""Standard library client. Only the server talks to Kia Connect."""
import json
import os
import shutil
import socket
import sys
import time
from pathlib import Path

from commands import parse_args, plan
from dashboard import dashboard, format_auto_plain, format_duration, format_power


def report(data):
    if "summary" in data and data["summary"]:
        summary = data["summary"]
        print(f"{summary['distance']} km   {summary['drive_time']} min   "
              f"Average {summary['avg_speed']} km/h   Peak {summary['max_speed']} km/h")
        for day in data.get("day_list", []):
            print(f"{day['yyyymmdd']}   {day['trip_count']} trips")
        for trip in data.get("trip_list", []):
            print(f"{trip['hhmmss']}   {trip['distance']} km   {trip['drive_time']} min")
            if trip.get("start_position") or trip.get("end_position"):
                def place(point):
                    if not point:
                        return "?"
                    return f"{point['latitude']:.5f}, {point['longitude']:.5f}"
                print(f"  Estimated   {place(trip['start_position'])} → {place(trip['end_position'])}")
        return
    labels = {"ac_limit_percent": "AC limit", "dc_limit_percent": "DC limit",
              "battery_percent": "Battery", "car_battery_percentage": "12 V battery",
              "power_kw": "Charging power", "target_celsius": "Cabin target"}
    units = {"power_kw": " kW", "target_celsius": " °C"}
    rows = []
    for key, value in data.items():
        if key in ("power_source", "charge_target_percent"):
            continue
        if key == "auto" and isinstance(value, dict):
            if value.get("enabled"):
                rows.append(("Auto charge", format_auto_plain(value, data.get("battery_percent"))))
            continue
        if key == "power_kw":
            rows.append(("Charging power", format_power(value, data.get("power_source"), verbose=True) or "unknown"))
            continue
        if key == "charge_remain_min":
            dur = format_duration(value)
            if dur:
                target = data.get("charge_target_percent")
                rows.append(("Time remaining", f"{dur} to {target}%" if target is not None else dur))
            continue
        label = labels.get(key, key.replace("_", " ").capitalize())
        if value is None:
            text = "unknown"
        elif isinstance(value, bool):
            text = "yes" if value else "no"
        elif isinstance(value, list):
            text = ", ".join(map(str, value)) or "none"
        else:
            text = str(value) + ("%" if "percent" in key else units.get(key, ""))
        rows.append((label, text))
    width = max(len(label) for label, _ in rows)
    for label, text in rows:
        print(f"{label:<{width}}  {text}")


def display(args, data):
    if args.json:
        print(json.dumps(data, allow_nan=False))
    elif args.command == "km":
        print(f"{data['km']:.12g}")
    elif args.command == "location":
        if "map" in data:
            print(data["map"])
        else:
            report({k: v for k, v in data.items() if k not in ("warning", "updated")})
    elif args.command == "status":
        columns = int(os.getenv("KIA_COLUMNS", "80" if args.color else "0"))
        color = args.color or not (args.plain or os.getenv("NO_COLOR"))
        if color and columns >= 36:
            print(dashboard(data, columns, cached=args.cached))
            return
        print("Kia Connect  /  " + ("cached status" if args.cached else "live status"))
        for field, label, unit in (
            ("updated", "Updated", ""), ("km", "Odometer", " km"),
            ("battery_percent", "Battery", "%"), ("range_km", "Range", " km"),
            ("plugged_in", "Plugged in", ""), ("charging", "Charging", ""),
            ("blower_on", "Cabin blower", ""), ("defrost_on", "Defrost", ""),
            ("target_celsius", "Cabin target", " °C"),
        ):
            value = data[field]
            if value is None:
                text = "unknown"
            elif isinstance(value, bool):
                text = "yes" if value else "no"
            else:
                text = f"{value}{unit}"
            print(f"{label:14}{text}")
        if data.get("charging") is True:
            if data.get("power_kw") is not None:
                print(f"{'Charge power':14}{format_power(data['power_kw'], data.get('power_source'), verbose=True)}")
            dur = format_duration(data.get("charge_remain_min"))
            if dur:
                target = data.get("charge_target_percent")
                print(f"{'Time remaining':14}{f'{dur} to {target}%' if target is not None else dur}")
        if isinstance(data.get("auto"), dict) and data["auto"].get("enabled"):
            print(f"{'Auto charge':14}{format_auto_plain(data['auto'], data.get('battery_percent'))}")
        from dashboard import detail_rows
        for label, text in detail_rows(data):
            print(f"{label:14}{text}")
    elif args.command == "spot":
        columns = int(os.getenv("KIA_COLUMNS", "80" if args.color else "0"))
        color = args.color or not (args.plain or os.getenv("NO_COLOR"))
        if color and columns >= 36:
            from dashboard import spot_dashboard
            print(spot_dashboard(data, columns))
            return
        print("Kia Connect  /  spot FI")
        print(f"{'Now':17}" + ("unknown" if data["now_snt"] is None else f"{data['now_snt']:.2f} snt/kWh"))
        win = data.get("window")
        if win:
            print(f"{'Cheapest window':17}{win['start_hhmm']} - {win['end_hhmm']} ({win['hours']:g} h)")
            print(f"{'Window avg':17}{win['avg_snt']:.2f} snt/kWh")
            print(f"{'Est. cost':17}~{data['est_kwh']:g} kWh at {data['kw']:g} kW, {data['est_eur']:.2f} €")
        stats = data.get("stats") or {}
        if stats.get("min_snt") is not None:
            print(f"{'24h min/avg/max':17}{stats['min_snt']:.2f} / {stats['avg_snt']:.2f} / {stats['max_snt']:.2f} snt/kWh")
        for hour in data.get("hourly") or []:
            mark = " *" if hour.get("selected") else ""
            print(f"  {hour['label']}:00  {hour['snt']:6.2f} snt/kWh{mark}")
    elif args.command == "charge" and args.action == "cheap":
        print(f"{'Window':13}{data['start']} - {data['end']} ({data['hours']:g} h)")
        print(f"{'Spot avg':13}{data['avg_snt']:.2f} snt/kWh ({data['min_snt']:.2f} - {data['max_snt']:.2f})")
        if data.get("battery_percent") is not None and data.get("ac_limit_percent") is not None:
            print(f"{'Charge':13}{data['battery_percent']}% -> {data['ac_limit_percent']}% "
                  f"(~{data['grid_kwh']:g} kWh at {data['kw']:g} kW, est. {data['est_eur']:.2f} €)")
        else:
            print(f"{'Estimate':13}~{data['grid_kwh']:g} kWh at {data['kw']:g} kW, est. {data['est_eur']:.2f} €")
        print(f"{'Result':13}{data['result']}")
    elif args.command == "auto":
        brackets = ", ".join(f"<={b['max_snt']:g} snt: {b['target_percent']}%" for b in data["brackets"])
        home = f"set ({data['radius_m']} m)" if data["home_configured"] else "not set"
        if data.get("at_home") is not None:
            home += f" ({'home' if data['at_home'] else 'away'}, {data['distance_m']} m)"
        rows = [
            ("Auto charge", "on" if data["enabled"] else "off"),
            ("Home", home),
            ("Brackets", brackets),
            ("Spot now", "unknown" if data.get("price_snt") is None else f"{data['price_snt']:.2f} snt/kWh"),
            ("Target", "unknown" if data.get("target_percent") is None else f"{data['target_percent']}%"),
        ]
        if data.get("battery_percent") is not None:
            rows.append(("Battery", f"{data['battery_percent']}% ({'charging' if data.get('charging') else 'idle'})"))
        if data.get("action"):
            rows.append(("Action", f"{data['action']} ({data['reason']})"))
        else:
            rows.append(("Decision", data["decision"]))
        if data.get("manual_override"):
            rows.append(("Override", f"manual {data['manual_override']}"))
        if data.get("last_action") and not data.get("action"):
            rows.append(("Last action", data["last_action"]))
        if data.get("result"):
            rows.append(("Result", data["result"]))
        for label, text in rows:
            print(f"{label:13}{text}")
    elif "result" not in data:
        report(data)
    elif args.command not in ("heat", "stop"):
        fields = [data["command"], data.get("action", "")]
        fields.extend(f"{k}={v}" for k, v in data.items()
                      if k not in ("command", "action", "result"))
        print(" ".join(filter(None, fields)) + f" ({data['result']})")
    else:
        action = "Stop cabin climate"
        if args.command == "heat":
            action = f"Requested {args.celsius:g} °C for {data['minutes']} min"
            extras = [label for key, label in (("defrost", "windshield defrost"),
                      ("wheel", "steering wheel heat"), ("rear", "rear window heat")) if data[key]]
            if extras:
                action += " with " + ", ".join(extras)
        print(f"{action} ({data['result']})")
        if "reported_celsius" in data:
            target = data["reported_celsius"]
            if target is None:
                print("Car target unavailable. Check kia status for the latest reading.")
            else:
                print(f"Car target {target:g} °C" +
                      (" (differs from request)" if target != args.celsius else ""))


def render(args, response):
    if response.get("error"):
        print("kia: " + response["error"], file=sys.stderr)
    if response.get("warning"):
        print("kia: " + response["warning"], file=sys.stderr)
    if "data" in response:
        data = response["data"]
        if data.get("warning") and not args.json:
            print("kia: " + data["warning"], file=sys.stderr)
        display(args, data)
    return response["code"]


def socket_path():
    return os.environ.get("KIA_SOCKET") or str(Path(os.environ.get(
        "XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "kiad" / "api.sock")


def call(path, request):
    wire = json.dumps(request, allow_nan=False).encode() + b"\n"
    if len(wire) > 16384:
        raise ValueError("Request too long")
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(130)
        connection.connect(path)
        # A dropped connection never causes a second control request.
        connection.sendall(wire)
        with connection.makefile("rb") as stream:
            reply = json.loads(stream.readline(2_000_000))
            if not isinstance(reply, dict) or reply.get("code") not in (0, 1, 2, 3):
                raise ValueError("Invalid reply")
            return reply


def main(argv):
    if argv[:1] in (["setup"], ["pin"]):
        if os.getenv("KIA_SOCKET"):
            print("kia: configure credentials on the server host.", file=sys.stderr)
            return 2
        admin = Path(sys.argv[0]).resolve().with_name("kiad")
        os.execv(admin, [str(admin), *argv])
    args = parse_args(argv or ["--help"])
    if (getattr(args, "dry_run", False)
            and not (args.command == "charge" and args.action == "cheap")
            and not (args.command == "auto" and args.action == "check")):
        display(args, plan(args) | {"result": "dry run, nothing sent"})
        return 0
    columns, lines = shutil.get_terminal_size((80, 24))
    if not sys.stdout.isatty():
        columns, lines = (80 if getattr(args, "color", False) else 0), 24
    if os.getenv("TERM") == "dumb" and sys.stdout.isatty():
        os.environ["NO_COLOR"] = "1"
    os.environ["KIA_COLUMNS"] = str(columns)
    request = {"version": 1, "argv": argv, "columns": columns, "lines": lines,
               "start_before": int(time.time()) + 30,
               "no_color": bool(os.getenv("NO_COLOR"))}
    try:
        response = call(socket_path(), request)
    except (FileNotFoundError, ConnectionRefusedError, PermissionError):
        print("kia: server unavailable. Check kiad.service or KIA_SOCKET.", file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print("kia: no valid reply. Check the car before retrying a control.", file=sys.stderr)
        return 3
    return render(args, response)
