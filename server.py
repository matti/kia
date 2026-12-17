"""Private, serialized Kia RPC service and passive parking collector."""
import io
import json
import logging
import os
import signal
import socketserver
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import autocharge
import chargerate
import kia
import parking
import remote
from commands import HELSINKI
from remote import CliError

SOCKET = Path("/run/kiad/api.sock")


def clock():
    # Include time spent suspended on a laptop.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class Service:
    def __init__(self, credentials, database=parking.DATABASE,
                 auto_path=autocharge.STATE_PATH, rate_path=chargerate.STATE_PATH):
        self.credentials = credentials
        self.database = database
        self.auto_path = auto_path
        self.rate_path = rate_path
        self.failures = 0
        self.next_poll = 0
        self.last_poll = None
        self.auto_failures = 0
        self.next_auto = 0
        self.last_auto = None

    def poll(self):
        if clock() < self.next_poll:
            return
        try:
            parking.collect(io.StringIO(self.credentials), self.database)
            self.last_poll = datetime.now(HELSINKI).isoformat(timespec="seconds")
            self.failures = 0
        except Exception as exc:
            self.failures += 1
            print(f"Parking poll failed ({type(exc).__name__})", file=sys.stderr, flush=True)
        delay = min(3600, parking.INTERVAL * 2 ** min(self.failures, 4))
        self.next_poll = clock() + delay

    def auto_poll(self):
        if not autocharge.is_enabled(self.auto_path) or clock() < self.next_auto:
            return
        try:
            autocharge.run_cycle(io.StringIO(self.credentials), self.auto_path, rate_path=self.rate_path)
            self.last_auto = datetime.now(HELSINKI).isoformat(timespec="seconds")
            self.auto_failures = 0
            until_quarter = max(30, 905 - (int(time.time()) % 900))
            delay = min(autocharge.INTERVAL, until_quarter)
        except Exception as exc:
            self.auto_failures += 1
            print(f"Auto-charge poll failed ({type(exc).__name__})", file=sys.stderr, flush=True)
            delay = min(1800, autocharge.INTERVAL * 2 ** min(self.auto_failures, 3))
        self.next_auto = clock() + delay

    def _handle_auto(self, args):
        try:
            if args.action is None:
                return {"code": 0, "data": autocharge.status_summary(self.auto_path)}
            store = autocharge.load_store(self.auto_path)
            if args.action == "on":
                if not store["config"].get("home"):
                    return {"code": 1, "error": "Set home location first with 'kia auto home' while parked at home."}
                store["config"]["enabled"] = True
                store["state"]["manual_override"] = None
                autocharge.save_store(self.auto_path, store)
                self.next_auto = 0
                return {"code": 0, "data": autocharge.status_summary(self.auto_path)}
            if args.action == "off":
                store["config"]["enabled"] = False
                store["state"]["paused_by_auto"] = False
                store["state"]["manual_override"] = None
                store["state"]["last_decision"] = "disabled"
                autocharge.save_store(self.auto_path, store)
                return {"code": 0, "data": autocharge.status_summary(self.auto_path)}
            if args.action == "brackets":
                store["config"]["brackets"] = autocharge.parse_brackets(args.items)
                autocharge.save_store(self.auto_path, store)
                self.next_auto = 0
                return {"code": 0, "data": autocharge.status_summary(self.auto_path)}
            if args.action == "home":
                if args.clear:
                    store["config"]["home"] = None
                    store["config"]["enabled"] = False
                    autocharge.save_store(self.auto_path, store)
                    return {"code": 0, "data": autocharge.status_summary(self.auto_path)}
                if args.latitude is not None:
                    lat, lon = args.latitude, args.longitude
                else:
                    vm, car = kia.connect(io.StringIO(self.credentials))
                    try:
                        pt = remote.locate(vm, car, SimpleNamespace(cached=True, vehicle=False))
                    except CliError:
                        pt = remote.locate(vm, car, SimpleNamespace(cached=False, vehicle=False))
                    lat, lon = pt["latitude"], pt["longitude"]
                store["config"]["home"] = {"lat": lat, "lon": lon, "radius_m": args.radius}
                autocharge.save_store(self.auto_path, store)
                return {"code": 0, "data": autocharge.status_summary(self.auto_path)}
            summary = autocharge.run_cycle(
                io.StringIO(self.credentials), self.auto_path,
                dry_run=args.dry_run, force_eval=True,
            )
            return {"code": 0, "data": summary}
        except CliError as exc:
            return {"code": 1, "error": str(exc)}
        except Exception as exc:
            return {"code": 1, "error": f"Auto-charge request failed ({type(exc).__name__})."}

    def request(self, obj):
        if not isinstance(obj, dict) or obj.get("version") != 1:
            return {"code": 2, "error": "Unsupported protocol version."}
        argv = obj.get("argv")
        columns, lines = obj.get("columns", 0), obj.get("lines", 24)
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 64
                or any(not isinstance(a, str) or not a.isprintable() for a in argv)
                or type(columns) is not int or type(lines) is not int):
            return {"code": 2, "error": "Invalid request."}
        # Ignore arbitrary client fields and revalidate the command server-side.
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                args = kia.parse_args(argv)
        except (SystemExit, ValueError):
            return {"code": 2, "error": "Invalid Kia command."}
        # A long preceding request or laptop sleep must not queue a control indefinitely.
        if "start_before" in obj and (type(obj["start_before"]) is not int
                                      or obj["start_before"] < time.time()):
            return {"code": 1, "error": "Request expired in queue. No command sent."}
        if args.command == "server":
            data = {"server": "running", "last_parking_poll": self.last_poll,
                    "consecutive_failures": self.failures,
                    "next_poll_seconds": max(0, round(self.next_poll - clock())),
                    "retention_days": parking.RETENTION // 86400}
            return {"code": 0, "data": data}
        if args.command == "auto":
            return self._handle_auto(args)
        reply = kia.execute(args, io.StringIO(self.credentials), self.database,
                            auto_path=self.auto_path, rate_path=self.rate_path)
        if (reply.get("code") == 0
                and (args.command == "status" or (args.command == "charge" and args.action == "status"))
                and not getattr(args, "cached", False)):
            auto_info = (reply.get("data") or {}).get("auto")
            if isinstance(auto_info, dict) and auto_info.get("action") in ("start", "stop"):
                last_at = autocharge.load_store(self.auto_path)["state"].get("last_action_at")
                if last_at is None or time.time() - last_at >= 60:
                    self.next_auto = 0
        if (args.command == "charge" and args.action in ("start", "stop")
                and not getattr(args, "dry_run", False) and reply.get("code") == 0):
            autocharge.record_manual(self.auto_path, args.action)
        if args.command == "location" and "data" in reply and obj.get("web_map") is True:
            from streetmap import mobile_map
            reply["data"]["streets"] = mobile_map(reply["data"])
            return reply
        if (args.command == "location" and "data" in reply and not args.json
                and not args.plain and columns >= 32 and lines >= 15):
            from streetmap import location
            data = reply["data"]
            data["map"] = location(data, min(columns, 512), min(lines, 200),
                                   args.zoom, args.color or not obj.get("no_color"))
        return reply


class Handler(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        try:
            line = self.rfile.readline(16385)
            if not line.endswith(b"\n") or len(line) > 16384:
                return
            try:
                request = json.loads(line)
            except (ValueError, RecursionError):
                return
            result = self.server.service.request(request)
            self.wfile.write(json.dumps(result, allow_nan=False).encode() + b"\n")
        except OSError:
            return


class Server(socketserver.UnixStreamServer):
    # Serializing polls and requests avoids concurrent logins and command replay.
    def __init__(self, path, service):
        self.service = service
        super().__init__(str(path), Handler)
        path.chmod(0o600)

    def handle_error(self, request, client_address):
        print("Request failed. Details withheld.", file=sys.stderr)

    def finish_request(self, request, client_address):
        signal.alarm(120)
        try:
            super().finish_request(request, client_address)
        finally:
            signal.alarm(0)

    def service_actions(self):
        signal.alarm(120)
        try:
            self.service.poll()
            self.service.auto_poll()
        finally:
            signal.alarm(0)


def main():
    logging.disable(logging.CRITICAL)
    os.umask(0o077)
    credentials = sys.stdin.read()
    if len(credentials.splitlines()) != 4:
        sys.exit("Missing Kia credentials. Run kia setup.")
    SOCKET.unlink(missing_ok=True)
    with Server(SOCKET, Service(credentials)) as server:
        server.serve_forever(poll_interval=1)


if __name__ == "__main__":
    main()
