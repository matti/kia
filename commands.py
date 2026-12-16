"""Shared CLI grammar. Both ends validate every command independently."""
import argparse
import math
from datetime import datetime, time as clock
from zoneinfo import ZoneInfo

HELSINKI = ZoneInfo("Europe/Helsinki")
DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def temperature(text):
    if text == "stop":
        return text
    value = float(text.replace(",", "."))
    if not 14 <= value <= 31.5 or not (value * 2).is_integer():
        raise argparse.ArgumentTypeError("use 14 to 31.5 °C in 0.5 °C steps")
    return value


def hours_arg(text):
    value = float(text.replace(",", "."))
    if not 0.25 <= value <= 23.75:
        raise argparse.ArgumentTypeError("use 0.25 to 23.75 hours")
    return value


def power_kw(text):
    value = float(text.replace(",", "."))
    if not 0.5 <= value <= 22.0:
        raise argparse.ArgumentTypeError("use 0.5 to 22 kW")
    return value


def hhmm(text):
    try:
        if not text or len(text) != 5 or clock.fromisoformat(text).strftime("%H:%M") != text:
            raise ValueError
    except ValueError:
        raise argparse.ArgumentTypeError("use HH:MM in 24-hour time") from None
    return text


def parse_args(argv):
    if argv and argv[0] == "details":
        argv = ["status", *argv[1:]]
    parser = argparse.ArgumentParser(
        prog="kia", description="Kia Connect EU • e-Soul",
        epilog="Use kia setup for the account and VIN. Use kia pin for the optional remote PIN.",
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, description in (
        ("server", "Show service and parking collector health"),
        ("status", "Request fresh vehicle status from the car (may wake the car)"),
        ("km", "Request the odometer in kilometres (may wake the car)"),
        ("heat", "Set cabin temperature or stop with 'kia heat stop'"),
        ("fry", "Shortcut for 'kia heat 23 --minutes 30 --defrost --wheel --rear'"),
    ):
        sub = commands.add_parser(name, help=description, allow_abbrev=False)
        sub.add_argument("--json", action="store_true", help="Print structured output")
        if name == "status":
            sub.add_argument("--cached", action="store_true", help="Read cached status without waking the car")
            style = sub.add_mutually_exclusive_group()
            style.add_argument("--plain", action="store_true", help="Use the plain text list")
            style.add_argument("--color", action="store_true", help="Force the color dashboard")
        if name == "km":
            sub.add_argument("--cached", action="store_true", help="Read cached odometer without waking the car")
        if name == "fry":
            sub.add_argument("--dry-run", action="store_true", help="Preview offline")
        if name == "heat":
            sub.add_argument("--dry-run", action="store_true", help="Preview offline")
            sub.add_argument("celsius", type=temperature, metavar="°C|stop",
                             help="Target in °C, e.g. 23, or stop")
            sub.add_argument("--defrost", action="store_true", help="Request windshield defrost")
            sub.add_argument("--wheel", action="store_true", help="Request steering wheel heat")
            sub.add_argument("--rear", action="store_true", help="Request rear window heat")
            sub.add_argument("--minutes", type=int, choices=range(1, 31),
                             metavar="1-30", help="Requested duration in minutes (default 5)")
    add_commands(commands)
    args = parser.parse_args(argv)
    validate(parser, args)
    if args.command == "fry":
        args.command = "heat"
        args.celsius = 23.0
        args.minutes = 30
        args.defrost = True
        args.wheel = True
        args.rear = True
    if args.command == "heat" and args.celsius == "stop":
        if args.defrost or args.wheel or args.rear or args.minutes is not None:
            parser.error("kia heat stop does not accept heating options")
        args.command = "stop"
    return args


def plan(args):
    if args.command not in ("heat", "stop"):
        return {key: value for key, value in vars(args).items()
                if key not in ("dry_run", "json", "cached") and value is not None}
    request = {"command": args.command}
    if args.command == "heat":
        request.update(celsius=args.celsius, minutes=args.minutes or 5, defrost=args.defrost,
                       wheel=args.wheel, rear=args.rear)
    return request


def days(text):
    if text == "daily":
        return list(range(7))
    try:
        return sorted({DAYS.index(day.lower()) for day in text.split(",")})
    except ValueError:
        raise argparse.ArgumentTypeError("use daily or e.g. mon,tue,wed,thu,fri") from None


def period(text):
    for fmt in ("%Y-%m-%d", "%Y-%m"):
        try:
            return datetime.strptime(text, fmt).strftime(fmt)
        except ValueError:
            pass
    raise argparse.ArgumentTypeError("use YYYY-MM-DD or YYYY-MM")


def add_commands(commands):
    def command(name, description, *, read=False, parent=commands):
        sub = parent.add_parser(name, help=description, allow_abbrev=False)
        sub.add_argument("--json", action="store_true", help="Print structured output")
        if not read:
            sub.add_argument("--dry-run", action="store_true", help="Preview offline")
        return sub

    charge = command("charge", "Show charging status, start, stop, cheap spot or set limits")
    charge.add_argument("--cached", action="store_true", help="Read cached status without waking the car")
    charge.add_argument("action", choices=("status", "start", "stop", "limit", "cheap"),
                        default="status", nargs="?")
    charge.add_argument("ac", type=int, nargs="?", help="AC target percentage for limit")
    charge.add_argument("dc", type=int, nargs="?", help="DC target, defaults to AC")
    charge.add_argument("--hours", type=hours_arg, help="Duration in hours for cheap (default: auto from battery)")
    charge.add_argument("--by", type=hhmm, help="Finish charging by HH:MM for cheap")
    charge.add_argument("--kw", type=power_kw, default=None, help="Charger power in kW for cheap (default 3.6)")

    spot = command("spot", "Show Finnish spot electricity prices and cheapest charging window", read=True)
    spot.add_argument("--hours", type=hours_arg, help="Window duration in hours (default 4)")
    spot.add_argument("--by", type=hhmm, help="Finish by HH:MM (Helsinki time)")
    spot.add_argument("--kw", type=power_kw, default=3.6, help="Charger power in kW for cost estimate (default 3.6)")
    spot_style = spot.add_mutually_exclusive_group()
    spot_style.add_argument("--plain", action="store_true", help="Use the plain text list")
    spot_style.add_argument("--color", action="store_true", help="Force the color chart")

    command("lock", "Lock the doors")
    command("unlock", "Unlock the doors")
    command("lights", "Flash hazard lights")
    command("horn", "Sound horn and flash hazard lights")
    command("valet", "Switch valet mode").add_argument("action", choices=("on", "off"))
    nav = command("navigate", "Send a destination to the car")
    nav.add_argument("latitude", type=float)
    nav.add_argument("longitude", type=float)
    nav.add_argument("name", nargs="?", default="Destination")

    schedule = command("schedule", "View or change departures and charging times", read=True)
    schedule.add_argument("--cached", action="store_true", help="Read cached schedules without waking the car")
    modes = schedule.add_subparsers(dest="action")
    heat = command("heat", "Set a departure time or disable a slot", parent=modes)
    heat.add_argument("start", help="Departure HH:MM or off")
    heat.add_argument("target", nargs="?", type=float, help="Scheduled temperature in °C")
    heat.add_argument("--slot", type=int, choices=(1, 2), default=1)
    heat.add_argument("--days", type=days, help="daily (default) or e.g. mon,wed,fri")
    heat.add_argument("--defrost", action="store_true")
    power = command("charge", "Set an off-peak window or disable it", parent=modes)
    power.add_argument("start", help="HH:MM or off")
    power.add_argument("end", nargs="?", help="HH:MM")
    power.add_argument("--prefer", action="store_true", help="Also allow charging outside this window")

    location = command("location", "Request the car's GPS position (may wake the car)", read=True)
    feed = location.add_mutually_exclusive_group()
    feed.add_argument("--cached", action="store_true", help="Use the last known position without waking the car")
    feed.add_argument("--vehicle", action="store_true", help="Use only the GPS point in cached vehicle status")
    location.add_argument("--zoom", type=int, choices=range(14, 19), default=16,
                          help="Map zoom (default 16, increase for a closer view)")
    style = location.add_mutually_exclusive_group()
    style.add_argument("--plain", action="store_true", help="Coordinates and time only")
    style.add_argument("--color", action="store_true", help="Force a color map")
    trips = command("trips", "Show day or month trip history", read=True)
    trips.add_argument("period", type=period, nargs="?", default=datetime.now(HELSINKI).date().isoformat())

    auto = command("auto", "Manage 24/7 spot-price bracket auto-charging", read=True)
    auto_modes = auto.add_subparsers(dest="action")
    command("on", "Enable automatic spot-price charging", read=True, parent=auto_modes)
    command("off", "Disable automatic spot-price charging", read=True, parent=auto_modes)
    auto_home = command("home", "Save home geofence from GPS or coordinates", read=True, parent=auto_modes)
    auto_home.add_argument("latitude", type=float, nargs="?")
    auto_home.add_argument("longitude", type=float, nargs="?")
    auto_home.add_argument("--radius", type=int, default=200, help="Geofence radius in metres (default 200)")
    auto_home.add_argument("--clear", action="store_true", help="Remove saved home geofence")
    auto_brackets = command("brackets", "Set PRICE:PERCENT brackets, e.g. 3:80 6:70 10:50 15:30", read=True, parent=auto_modes)
    auto_brackets.add_argument("items", nargs="+", metavar="PRICE:PERCENT")
    command("check", "Evaluate auto-charging decision now", parent=auto_modes)


def validate(parser, args):
    if args.command == "charge":
        if args.action not in ("status", "cheap") and args.cached:
            parser.error("--cached only applies to kia charge status or cheap")
        if args.action != "cheap" and (args.hours is not None or args.by is not None or args.kw is not None):
            parser.error("--hours, --by and --kw only apply to kia charge cheap")
        if args.action == "cheap" and args.kw is None:
            args.kw = 3.6
        if args.action == "limit":
            if args.dc is None:
                args.dc = args.ac
            if any(x not in range(10, 101, 10) for x in (args.ac, args.dc)):
                parser.error("use kia charge limit AC [DC] in steps of 10 percent")
        elif args.ac is not None or (args.action == "status" and args.dry_run):
            parser.error("use kia charge [status|start|stop|cheap] or kia charge limit AC [DC]")
    elif args.command == "navigate":
        if not (-90 <= args.latitude <= 90 and -180 <= args.longitude <= 180):
            parser.error("invalid latitude or longitude")
        if not args.name.isprintable():
            parser.error("use a printable destination name")
    elif args.command == "auto":
        if args.action == "home":
            if args.clear and (args.latitude is not None or args.longitude is not None):
                parser.error("--clear cannot be combined with coordinates")
            if (args.latitude is None) != (args.longitude is None):
                parser.error("provide both latitude and longitude, or omit both")
            if args.latitude is not None and not (-90 <= args.latitude <= 90 and -180 <= args.longitude <= 180):
                parser.error("invalid latitude or longitude")
            if not 50 <= args.radius <= 2000:
                parser.error("use radius between 50 and 2000 metres")
        elif args.action == "brackets":
            seen = set()
            for item in args.items:
                if ":" not in item:
                    parser.error(f"invalid bracket '{item}', use PRICE:PERCENT")
                raw_price, raw_pct = item.split(":", 1)
                try:
                    price = float(raw_price.replace(",", "."))
                    pct = int(raw_pct)
                except ValueError:
                    parser.error(f"invalid bracket '{item}', use PRICE:PERCENT")
                if not math.isfinite(price) or not -50 <= price <= 500 or not 10 <= pct <= 100:
                    parser.error(f"bracket '{item}' out of range (-50..500 snt, 10..100%)")
                if price in seen:
                    parser.error(f"duplicate price threshold {price:g}")
                seen.add(price)
    elif args.command == "schedule" and args.action:
        if args.cached:
            parser.error("--cached only applies when viewing schedules")
        if args.start == "off":
            if (args.action == "heat" and (args.target is not None or args.days or args.defrost)
                    or args.action == "charge" and (args.end or args.prefer)):
                parser.error("off does not accept additional settings")
            return
        times = [args.start]
        if args.action == "charge":
            times.append(args.end)
            if args.end == args.start:
                parser.error("use different start and end times")
        else:
            if args.target is None or not 17 <= args.target <= 27 or not (args.target * 2).is_integer():
                parser.error("Kia scheduled departures encode 17 to 27 °C in half-degree steps")
            args.days = args.days or list(range(7))
        for value in times:
            try:
                if not value or len(value) != 5 or clock.fromisoformat(value).strftime("%H:%M") != value:
                    raise ValueError
            except ValueError:
                parser.error("use HH:MM in 24-hour time")
