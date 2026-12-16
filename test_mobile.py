"""Private web frontend tests with simulated identity and vehicle responses."""
from http.client import HTTPConnection
import json
import os
import threading
import unittest
from email.message import Message
from unittest.mock import patch

import mobile

LOGIN = "owner@example.org"
HOST = "kiad.example.ts.net"
CONFIG = {"host": HOST, "owner": mobile.owner(LOGIN)}
HEADERS = {"Tailscale-User-Login": LOGIN, "Host": HOST, "X-Forwarded-Proto": "https",
           "Origin": "https://" + HOST, "Content-Type": "application/json", "X-Kia-Client": "1"}


class MobileTest(unittest.TestCase):
    def test_strict_identity_and_origin(self):
        for key in HEADERS:
            with self.subTest(key=key):
                headers = Message()
                for k, v in HEADERS.items():
                    headers[k] = v
                self.assertTrue(mobile.authorized(headers, CONFIG, True))
                del headers[key]
                self.assertFalse(mobile.authorized(headers, CONFIG, True))
                headers[key] = "other"
                self.assertFalse(mobile.authorized(headers, CONFIG, True))

    def test_no_admin_or_shell(self):
        for value in (None, {}, [], ["setup"], ["pin"], ["web"], ["heat", 23],
                      ["windows", "open"], ["port", "open"], ["status", "-h"]):
            with self.assertRaises(ValueError):
                mobile.request(value)
        self.assertTrue(mobile.request(["location", "--cached"])["web_map"])
        self.assertEqual(mobile.request(["spot"])["argv"], ["spot"])
        self.assertEqual(mobile.request(["charge", "cheap", "--by", "07:00"])["argv"][:2], ["charge", "cheap"])
        self.assertEqual(mobile.request(["auto"])["argv"], ["auto"])
        self.assertEqual(mobile.request(["auto", "on"])["argv"], ["auto", "on"])
        self.assertEqual(mobile.request(["auto", "brackets", "3:80", "10:50"])["argv"][:2], ["auto", "brackets"])

    def test_wait_for_dedicated_https_listener(self):
        target = "http://127.0.0.1:34000"
        site = {"Handlers": {"/": {"Proxy": target}}}
        config = {"Foreground": {"session": {"Web": {HOST + ":443": site}}}}
        self.assertFalse(mobile.https_ready({}, HOST, target))
        self.assertFalse(mobile.https_ready(config, HOST, target + "1"))
        self.assertTrue(mobile.https_ready(config, HOST, target))

    def test_loopback_uid(self):
        row = "1: 0100007F:20AC 0100007F:20AD 01 0 0 0 123 0 0\n"
        with patch("builtins.open", unittest.mock.mock_open(read_data=row)), patch.object(os, "getuid", return_value=123):
            self.assertTrue(mobile.trusted_proxy(8364, 8365))
            self.assertFalse(mobile.trusted_proxy(8365, 8364))
        with patch("builtins.open", unittest.mock.mock_open(read_data=row)), patch.object(os, "getuid", return_value=124):
            self.assertFalse(mobile.trusted_proxy(8364, 8365))

    def test_web_boundary(self):
        with mobile.Mobile(("127.0.0.1", 0), mobile.Handler) as http:
            http.config = CONFIG
            http.busy = threading.Lock()
            http.rpc = "test.sock"
            http.assets = {"/": b"page"}
            thread = threading.Thread(target=http.serve_forever, args=(.03,), daemon=True)
            thread.start()
            def send(method, path, body=None, headers=HEADERS):
                client = HTTPConnection(*http.server_address, timeout=3)
                try:
                    client.request(method, path, body, headers)
                    response = client.getresponse()
                    return response.status, response.read()
                finally:
                    client.close()
            try:
                with patch("mobile.call", return_value={"code": 0, "data": {}}) as rpc:
                    self.assertEqual(send("GET", "/"), (200, b"page"))
                    self.assertEqual(send("GET", "/", headers={"Host": "kiad.", "X-Forwarded-Proto": "http"})[0], 302)
                    self.assertEqual(send("GET", "/", headers={"Host": "kiad"})[0], 302)
                    self.assertEqual(send("GET", "/", headers={"Host": "evil.invalid", "X-Forwarded-Proto": "http"})[0], 403)
                    self.assertEqual(send("GET", "/api")[0], 404)
                    self.assertEqual(send("GET", "/../server.py")[0], 404)
                    self.assertEqual(send("POST", "/api", '["unlock"]', HEADERS | {"Origin":"https://other.invalid"})[0], 403)
                    self.assertEqual(send("POST", "/api", '["setup"]')[0], 400)
                    with http.busy:
                        self.assertEqual(send("POST", "/api", '["unlock"]')[0], 409)
                    rpc.assert_not_called()
                    code, data = send("POST", "/api", '["charge","stop"]')
                    self.assertEqual((code, json.loads(data)["code"]), (200, 0))
                    rpc.assert_called_once()
                    self.assertEqual(rpc.call_args.args[1]["argv"], ["charge","stop"])
            finally:
                http.shutdown()
                thread.join(2)
