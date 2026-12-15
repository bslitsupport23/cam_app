import os
import socket
import unittest
from unittest.mock import patch

from services import offline_guard


class OfflineGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        offline_guard.uninstall()

    def tearDown(self) -> None:
        offline_guard.uninstall()

    def test_off_without_env(self) -> None:
        with patch.dict(os.environ, {"MODLY_OFFLINE": ""}):
            self.assertFalse(offline_guard.install())
        self.assertFalse(offline_guard.is_installed())

    def test_remote_lookup_and_connect_blocked(self) -> None:
        self.assertTrue(offline_guard.install(force=True))
        with self.assertRaises(offline_guard.OfflineError):
            socket.getaddrinfo("huggingface.co", 443)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            with self.assertRaises(offline_guard.OfflineError):
                sock.connect(("8.8.8.8", 53))
            with self.assertRaises(offline_guard.OfflineError):
                sock.connect_ex(("1.1.1.1", 443))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            with self.assertRaises(offline_guard.OfflineError):
                udp.sendto(b"x", ("8.8.8.8", 53))

    def test_loopback_still_works(self) -> None:
        offline_guard.install(force=True)
        self.assertTrue(socket.getaddrinfo("127.0.0.1", 80))
        self.assertTrue(socket.getaddrinfo("localhost", 80))
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        try:
            with socket.create_connection(server.getsockname(), timeout=5):
                pass
        finally:
            server.close()

    def test_local_host_rules(self) -> None:
        self.assertTrue(offline_guard._is_local_host("127.0.0.5"))
        self.assertTrue(offline_guard._is_local_host("::1"))
        self.assertTrue(offline_guard._is_local_host("[::1]"))
        self.assertFalse(offline_guard._is_local_host("192.168.1.10"))
        self.assertFalse(offline_guard._is_local_host("localhost.evil.com"))
        self.assertFalse(offline_guard._is_local_host(""))


if __name__ == "__main__":
    unittest.main()
