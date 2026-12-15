"""Exercise both sides of the RPC boundary without a network or vehicle."""
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import client
import server


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "api.sock"
        self.service = server.Service("test@example.org\nABCDEFGH123456789\nfake pass\n1234\n")
        self.network = self.enterContext(patch("kia.connect", side_effect=AssertionError))

    def test_roundtrip(self):
        with server.Server(self.path, self.service) as listener:
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            def query():
                self.reply = client.call(str(self.path), {"version": 1, "argv": ["server"]})
            thread = threading.Thread(target=query)
            thread.start()
            listener.timeout = 3
            listener.handle_request()
            thread.join(3)
            self.assertEqual(self.reply["data"]["server"], "running")
            self.assertNotIn("fake pass", json.dumps(self.reply))
            self.network.assert_not_called()

    def test_untrusted_input(self):
        for req in [None, {}, {"version": 1, "argv": ["heat", "31.1"]},
                    {"version": 1, "argv": ["setup"]}, {"version": 1, "argv": ["--help"]},
                    {"version": 1, "argv": ["lock"], "columns": "oops"},
                    {"version": 1, "argv": ["heat", "stop", "--defrost"]}]:
            self.assertEqual(self.service.request(req)["code"], 2)
        self.network.assert_not_called()

    def test_offline_preview(self):
        with patch("client.call") as send, redirect_stdout(io.StringIO()):
            self.assertEqual(client.main(["heat", "25", "--dry-run"]), 0)
            send.assert_not_called()

    def test_expired_control_never_reaches_car(self):
        response = self.service.request({"version": 1, "argv": ["heat", "25"], "start_before": 1})
        self.assertIn("No command sent", response["error"])
        self.network.assert_not_called()

    def test_control_is_never_replayed_after_a_disconnect(self):
        with patch("client.call", side_effect=ConnectionResetError) as send, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(client.main(["charge", "stop"]), 3)
            send.assert_called_once()

    def test_control_result(self):
        with patch("kia.execute", return_value={"code": 3, "data": {
                "command": "stop", "result": "unconfirmed"}}) as execute:
            reply = self.service.request({"version": 1, "argv": ["heat", "stop"]})
            execute.assert_called_once()
            self.assertEqual(execute.call_args.args[0].command, "stop")
            self.assertEqual(reply["code"], 3)

    def test_poll_backoff_recovery_and_redaction(self):
        with patch("server.clock", return_value=1000) as clock, \
                patch("parking.collect", side_effect=[RuntimeError("secret"), None]) as poll, \
                redirect_stderr(io.StringIO()) as err:
            self.service.poll()
            self.assertNotIn("secret", err.getvalue())
            self.service.poll()
            self.assertEqual(poll.call_count, 1)
            self.assertEqual(self.service.next_poll, 1600)
            clock.return_value = 1600
            self.service.poll()
            self.assertEqual(self.service.failures, 0)
            self.assertIsNotNone(self.service.last_poll)
            self.assertEqual(self.service.next_poll, 1900)

    def test_client_output(self):
        out = io.StringIO()
        with patch.dict(os.environ, KIA_SOCKET=str(self.path)), \
                patch("client.call", side_effect=lambda path, req: self.service.request(req)), \
                redirect_stdout(out):
            self.assertEqual(client.main(["server", "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["server"], "running")
