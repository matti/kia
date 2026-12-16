"""Private HTTPS frontend for kiad. Runs as part of the desktop service."""
import hashlib
import http.server
import json
import os
import signal
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

from client import call

RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", "/run/user/" + str(os.getuid())))
STATE = Path.home() / ".local/state/kiad/tailscale"
NET = RUNTIME / "kiad-net"
TS = ["tailscale", "--socket=" + str(NET / "ts.sock")]
CONFIG = Path.home() / ".config/kia/mobile.json"
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.css": ("app.css", "text/css"), "/app.js": ("app.js", "text/javascript"),
          "/scene.js": ("scene.js", "text/javascript"), "/icon.png": ("icon.png", "image/png"),
          "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json")}
COMMANDS = {"status", "heat", "fry", "charge", "lock", "unlock", "lights", "horn", "windows",
            "port", "valet", "location", "trips", "schedule", "navigate", "server"}


def owner(login):
    return hashlib.sha256(login.encode()).hexdigest()


def configure(enable):
    if not enable:
        CONFIG.unlink(missing_ok=True)
        return
    status = json.loads(subprocess.check_output(["tailscale", "status", "--json"]))
    node = status["Self"]
    login = status["User"][str(node["UserID"])]["LoginName"]
    host = node["DNSName"].rstrip(".")
    if not login or not host or node.get("Tags") or status["BackendState"] != "Running":
        sys.exit("Sign in to Tailscale on an untagged device first.")
    if "." not in host:
        sys.exit("Enable MagicDNS first.")
    name = "kiad." + host.split(".", 1)[1]
    CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    CONFIG.write_text(json.dumps({"host": name, "owner": owner(login)}))
    print(f"https://{name}/")


def trusted_proxy(peer, local):
    # Reject direct loopback connections from other unprivileged user accounts.
    source = f"0100007F:{peer:04X}"
    target = f"0100007F:{local:04X}"
    with open("/proc/net/tcp") as connections:
        for line in connections:
            fields = line.split()
            if fields[1:4] == [source, target, "01"]:
                return int(fields[7]) == os.getuid()
    return False


def authorized(headers, config, post=False):
    if (headers.get_all("Host") != [config["host"]]
            or headers.get_all("X-Forwarded-Proto") != ["https"]
            or len(headers.get_all("Tailscale-User-Login", [])) != 1
            or owner(headers["Tailscale-User-Login"]) != config["owner"]):
        return False
    return not post or (headers.get_all("Origin") == ["https://" + config["host"]]
                        and headers.get_all("X-Kia-Client") == ["1"]
                        and headers.get_content_type() == "application/json")


def request(argv):
    if (not isinstance(argv, list) or not 1 <= len(argv) <= 48
            or not all(isinstance(s, str) and s.isprintable() for s in argv)
            or argv[0] not in COMMANDS or any(s in ("--help", "-h") for s in argv)):
        raise ValueError
    return {"version": 1, "argv": argv, "start_before": int(time.time()) + 30,
            "web_map": argv[0] == "location"}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, payload=b"", mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                         "object-src 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        # Serve omits the protocol header on its plain HTTP listener.
        if (self.path == "/" and self.headers.get("X-Forwarded-Proto") in (None, "http")
                and self.headers.get("Host") in ("kiad", "kiad.", self.server.config["host"])):
            self.send_response(302)
            self.send_header("Location", "https://" + self.server.config["host"] + "/")
            self.end_headers()
            return
        if not authorized(self.headers, self.server.config):
            return self.send(403)
        if self.path not in STATIC:
            return self.send(404)
        self.send(200, self.server.assets[self.path], STATIC[self.path][1])

    def do_POST(self):
        if self.path != "/api" or not authorized(self.headers, self.server.config, True):
            return self.send(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096 or self.headers.get("Transfer-Encoding"):
                return self.send(400)
            obj = request(json.loads(self.rfile.read(size)))
        except (ValueError, RecursionError):
            return self.send(400)
        if not self.server.busy.acquire(blocking=False):
            return self.send(409)
        try:
            reply = call(self.server.rpc, obj)
        except (OSError, ValueError):
            return self.send(502)
        finally:
            self.server.busy.release()
        self.send(200, json.dumps(reply, allow_nan=False).encode())


class Mobile(http.server.ThreadingHTTPServer):
    def verify_request(self, sock, address):
        sock.settimeout(8)
        return trusted_proxy(address[1], self.server_port)

    def handle_error(self, request, address):
        pass


def node_status():
    try:
        return json.loads(subprocess.check_output(TS + ["status", "--json"],
                          stderr=subprocess.DEVNULL, timeout=5))
    except (subprocess.SubprocessError, ValueError):
        return {}


def https_ready(config, host, target):
    for session in config.get("Foreground", {}).values():
        site = session.get("Web", {}).get(host + ":443", {})
        if site.get("Handlers", {}).get("/", {}).get("Proxy") == target:
            return True
    return False


def run_node(http):
    """Use a separate userspace identity. Never change the laptop's Tailscale profile."""
    for directory in (STATE, NET):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
    children = []
    try:
        if not node_status():
            children.append(subprocess.Popen(
                ["tailscaled", "--tun=userspace-networking", "--port=0", "--no-logs-no-support",
                 "--socket=" + str(NET / "ts.sock"), "--statedir=" + str(STATE)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        while all(child.poll() is None for child in children):
            status = node_status()
            if status.get("BackendState") == "Running":
                name = status["Self"]["DNSName"].rstrip(".")
                if name != http.config["host"]:
                    sys.exit("Check the kiad hostname and tailnet before serving.")
                break
            time.sleep(2)
        else:
            return
        target = f"http://127.0.0.1:{http.server_port}"
        children.append(subprocess.Popen(TS + ["serve", "--https=443", target], stdin=subprocess.DEVNULL))
        # Serve uses an optimistic config revision. Register the redirect only
        # after the HTTPS session has committed its configuration.
        for _ in range(50):
            if children[-1].poll() is not None:
                return
            config = json.loads(subprocess.check_output(TS + ["serve", "status", "--json"], timeout=5))
            if https_ready(config, http.config["host"], target):
                children.append(subprocess.Popen(TS + ["serve", "--http=80", target],
                                                 stdin=subprocess.DEVNULL))
                break
            time.sleep(.2)
        while all(child.poll() is None for child in children):
            time.sleep(5)
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def serve():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with Mobile(("127.0.0.1", 0), Handler) as http:
        http.config = json.loads(CONFIG.read_text())
        http.busy = threading.Lock()
        http.rpc = str(RUNTIME / "kiad/api.sock")
        with zipfile.ZipFile(sys.argv[0]) as archive:
            http.assets = {url: archive.read("web/" + f) for url, (f, _) in STATIC.items()}
        threading.Thread(target=http.serve_forever, daemon=True).start()
        while True:
            try:
                run_node(http)
            except (subprocess.SubprocessError, ValueError, OSError):
                print("Tailscale unavailable. Retrying.", file=sys.stderr)
            time.sleep(10)


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] in (["on"], ["off"]):
        configure(sys.argv[1] == "on")
    elif sys.argv[1:] == ["login"]:
        sys.exit(subprocess.call(TS + ["up", "--hostname=kiad", "--accept-dns=false", "--accept-routes=false"]))
    elif sys.argv[1:] == ["serve"] and CONFIG.exists():
        serve()
