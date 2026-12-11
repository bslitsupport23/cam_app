"""The display name is taken from the logged-in Windows account, read from this PC only."""
import os
import unittest
from unittest import mock

from lanchat.core import protocol as P
from lanchat.core import sysuser

ENV = {"USERNAME": "asha.s", "USERDOMAIN": "CORP", "COMPUTERNAME": "PC042"}


class SystemNameTests(unittest.TestCase):
    def test_real_name_is_usable(self):
        name = sysuser.system_name()
        self.assertTrue(name)
        self.assertEqual(name, P.clean_name(name))
        self.assertLessEqual(len(name), P.MAX_NAME)

    def test_order_of_sources(self):
        with mock.patch.object(sysuser.os, "name", "nt"), \
                mock.patch.object(sysuser, "_logon_cache_name", return_value="Asha Sharma"), \
                mock.patch.object(sysuser, "_local_full_name", return_value="Local Name"):
            self.assertEqual(sysuser.system_name(), "Asha Sharma")
        with mock.patch.object(sysuser.os, "name", "nt"), \
                mock.patch.object(sysuser, "_logon_cache_name", side_effect=OSError), \
                mock.patch.object(sysuser, "_local_full_name", return_value="Local Name"):
            self.assertEqual(sysuser.system_name(), "Local Name")
        with mock.patch.object(sysuser.os, "name", "nt"), \
                mock.patch.object(sysuser, "_logon_cache_name", return_value=""), \
                mock.patch.object(sysuser, "_local_full_name", return_value=""), \
                mock.patch.dict(os.environ, ENV):
            self.assertEqual(sysuser.system_name(), "asha.s")

    def test_cached_name_only_for_the_same_user(self):
        with mock.patch.dict(os.environ, ENV):
            self.assertTrue(sysuser._same_user("CORP\\asha.s"))
            self.assertTrue(sysuser._same_user("corp\\ASHA.S"))
            self.assertTrue(sysuser._same_user("asha.s@corp.local"))
            self.assertFalse(sysuser._same_user("CORP\\bharat"))       # someone else signed in last
            self.assertFalse(sysuser._same_user("OTHER\\asha.s"))
            self.assertFalse(sysuser._same_user(""))
            self.assertTrue(sysuser.is_domain_account())
            self.assertEqual(sysuser.sam_user(), "CORP\\asha.s")

    def test_names_are_cleaned(self):
        with mock.patch.object(sysuser.os, "name", "nt"), \
                mock.patch.object(sysuser, "_logon_cache_name", return_value="Asha‮ <b>x</b>\n"):
            self.assertEqual(sysuser.system_name(), "Asha ‹b›x‹/b›")

    def test_never_empty(self):
        with mock.patch.object(sysuser.os, "name", "posix"), \
                mock.patch.object(sysuser, "login_name", return_value=""):
            self.assertEqual(sysuser.system_name(), "User")

    def test_no_directory_calls(self):
        """Nothing in the module may ask a domain controller."""
        src = open(sysuser.__file__, encoding="utf-8").read()
        code = src.split('"""', 2)[2]                       # skip the docstring that names them
        for banned in ("GetUserNameEx", "ldap", "DsGetDc", "NetUserGetInfo(\"", "ADsGetObject"):
            self.assertNotIn(banned, code)


if __name__ == "__main__":
    unittest.main()
