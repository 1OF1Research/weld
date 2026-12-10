"""Service greetings: down and unverifiable are different answers.

Run:  python3 -m unittest discover -s tests -v
"""

import errno
import os
import socket
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from weld import cli, sense


class GreetingServer:
    """One local listener that greets each connection the same way."""

    def __init__(self, banner):
        self.banner = banner
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        with conn:
            if self.banner:
                conn.sendall(self.banner)

    def close(self):
        self.sock.close()
        self.thread.join(timeout=5)


class TestServices(unittest.TestCase):
    def greet(self, banner, expect="220 "):
        server = GreetingServer(banner)
        self.addCleanup(server.close)
        return sense.services([{"name": "planted", "port": server.port,
                                "expect": expect}])[0]

    def test_right_greeting_is_up(self):
        entry = self.greet(b"220 planted ready\r\n")
        self.assertEqual(entry["status"], "up")
        self.assertIs(entry["up"], True)

    def test_wrong_greeting_is_down(self):
        entry = self.greet(b"554 no service here\r\n")
        self.assertEqual(entry["status"], "down")
        self.assertIs(entry["up"], False)

    def test_no_greeting_is_down(self):
        entry = self.greet(b"")
        self.assertEqual(entry["status"], "down")
        self.assertIs(entry["up"], False)

    def test_refused_is_down(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        entry = sense.services([{"name": "planted", "port": port}])[0]
        self.assertEqual(entry["status"], "down")
        self.assertIs(entry["up"], False)
        self.assertEqual(entry["error"], "ConnectionRefusedError")

    def test_unreachable_is_unverifiable_never_down(self):
        for exc in (OSError(errno.EHOSTUNREACH, "no route"),
                    TimeoutError("timed out"),
                    PermissionError(errno.EACCES, "walled")):
            with mock.patch.object(sense.socket, "create_connection",
                                   side_effect=exc):
                entry = sense.services(
                    [{"name": "planted", "port": 1}])[0]
            self.assertEqual(entry["status"], "unverifiable")
            self.assertIsNone(entry["up"])

    def test_silent_after_connecting_is_down(self):
        sock = mock.MagicMock()
        sock.__enter__.return_value = sock
        sock.recv.side_effect = TimeoutError("timed out")
        with mock.patch.object(sense.socket, "create_connection",
                               return_value=sock):
            entry = sense.services([{"name": "planted", "port": 1}])[0]
        self.assertEqual(entry["status"], "down")
        self.assertIs(entry["up"], False)

    def test_cli_keeps_the_two_answers_apart(self):
        services = [{"name": "a", "status": "down", "up": False},
                    {"name": "b", "status": "unverifiable", "up": None},
                    {"name": "c", "status": "up", "up": True},
                    {"name": "old-state", "up": False}]
        self.assertEqual(cli._service_names(services, "down"),
                         ["a", "old-state"])
        self.assertEqual(cli._service_names(services, "unverifiable"),
                         ["b"])


if __name__ == "__main__":
    unittest.main()
