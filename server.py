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

import kia
import parking
from commands import HELSINKI

SOCKET = Path("/run/kiad/api.sock")


def clock():
    # Include time spent suspended on a laptop.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class Service:
    def __init__(self, credentials, database=parking.DATABASE):
        self.credentials = credentials
        self.database = database
        self.failures = 0
        self.next_poll = 0
        self.last_poll = None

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
        reply = kia.execute(args, io.StringIO(self.credentials), self.database)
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
