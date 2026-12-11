import unittest

from lanchat.core import netfilter as nf


class LanOnlyTests(unittest.TestCase):
    def test_private_ranges_allowed(self):
        for ip in ("10.0.0.1", "10.255.255.254", "172.16.0.1", "172.31.255.254", "192.168.0.10",
                   "192.168.255.254", "169.254.10.20", "::ffff:192.168.1.5"):
            self.assertTrue(nf.is_lan_ip(ip), ip)

    def test_public_and_special_refused(self):
        for ip in ("8.8.8.8", "1.1.1.1", "172.15.255.255", "172.32.0.1", "192.169.0.1", "11.0.0.1",
                   "100.64.0.1", "0.0.0.0", "255.255.255.255", "224.0.0.1", "239.255.80.80",
                   "2001:4860:4860::8888", "fe80::1", "::1", "", "not an ip", "192.168.1", "10.0.0.256",
                   None):
            self.assertFalse(nf.is_lan_ip(ip), ip)

    def test_loopback_only_when_enabled(self):
        self.assertFalse(nf.is_lan_ip("127.0.0.1"))
        self.assertTrue(nf.is_lan_ip("127.0.0.1", allow_loopback=True))
        self.assertFalse(nf.is_lan_ip("8.8.8.8", allow_loopback=True))

    def test_require_lan(self):
        self.assertEqual(nf.require_lan("10.1.2.3"), "10.1.2.3")
        with self.assertRaises(nf.NotLanError):
            nf.require_lan("52.1.2.3")
        self.assertTrue(issubclass(nf.NotLanError, ValueError))

    def test_local_ips_are_lan(self):
        for ip in nf.local_lan_ips():
            self.assertTrue(nf.is_lan_ip(ip))

    def test_broadcast_targets(self):
        self.assertEqual(nf.broadcast_targets("192.168.1.20"),
                         ["255.255.255.255", "192.168.1.255", "192.168.255.255"])


if __name__ == "__main__":
    unittest.main()
