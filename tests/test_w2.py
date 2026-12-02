import base64
import ctypes
import io
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from core import platform_support
from core.windows_rename import RenameInformation, rename_buffer
from experiments.windows_qualification import REQUIRED_GROUPS, qualify_groups


def encode(value):
    return base64.b64encode(json.dumps(value).encode()).decode()


def bridge_arguments():
    return ["--project", r"C:\project", "--contract", r"C:\approved.json",
            "--check-id=check", "--attempt-id", "0" * 32 + "." + "a" * 64,
            "--receipt", r"C:\receipt.json", "--log", r"C:\output.log", "--",
            r"C:\python.exe", "-c", "spaces é ' ‘ ’ “ ” \" $();`\nline"]


class W2Tests(unittest.TestCase):
    def test_windows_coordination_dispatch_has_no_environment_fallback(self):
        with (patch.object(platform_support, "WINDOWS", True),
              patch.object(platform_support, "windows_fs", create=True) as backend,
              patch.dict(os.environ, {"USERPROFILE": "mutable", "HOME": "different"})):
            backend.account_profile.return_value = Path("trusted")
            self.assertEqual(platform_support.coordination_home(), Path("trusted"))
            backend.account_profile.side_effect = OSError("Profile unavailable")
            with self.assertRaises(OSError):
                platform_support.coordination_home()

    def test_rename_layout_and_allocation(self):
        self.assertEqual(ctypes.alignment(RenameInformation), 8)
        self.assertEqual(ctypes.sizeof(RenameInformation), 24)
        self.assertEqual((RenameInformation.root.offset, RenameInformation.length.offset,
                          RenameInformation.name.offset), (8, 16, 20))
        for filename in ("x", "é", "O’Neil-😀"):
            with self.subTest(filename=filename):
                encoded = filename.encode("utf-16-le")
                for exclusive in (False, True):
                    buffer = rename_buffer(123, filename, exclusive=exclusive)
                    native = RenameInformation.from_buffer(buffer)
                    self.assertEqual(len(buffer), 24 + len(encoded))
                    self.assertEqual((native.root, native.replace, native.length),
                                     (123, int(not exclusive), len(encoded)))
                    self.assertEqual(buffer[20:20 + len(encoded)], encoded)

    def test_bridge_rejects_malformed_payload_before_dispatch(self):
        from aiauto_local import main

        good = bridge_arguments()
        invalid = [encode(good) + "!", base64.b64encode(b"\xff").decode(),
                   base64.b64encode(b"{").decode(), encode({"args": good}),
                   encode(good + [42]), encode(good + ["\x00"]), encode(good + ["\ud800"]),
                   encode(["--timeout", "8", *good]), encode(good[:11]),
                   encode([*good[:5], "wrong-attempt", *good[6:]])]
        with patch("aiauto_local.check_main", return_value=0) as bridge:
            for payload in invalid:
                with self.subTest(payload=payload), patch("sys.stderr", new=io.StringIO()):
                    self.assertEqual(main(["--windows-handoff", payload]), 2)
            bridge.assert_not_called()
            self.assertEqual(main(["--windows-handoff", encode(good)]), 0)
            bridge.assert_called_once_with(streaming=True, standalone=False, argv=good)

    def test_exact_groups_and_completed_outcomes(self):
        class Fixture(unittest.TestCase):
            pass

        for name in REQUIRED_GROUPS:
            setattr(Fixture, "test_" + name, lambda self: None)

        def suite(names):
            return unittest.TestSuite(Fixture("test_" + name) for name in names)

        self.assertEqual(len(REQUIRED_GROUPS), 7)
        for names in ((), REQUIRED_GROUPS[:-1], (*REQUIRED_GROUPS, REQUIRED_GROUPS[0])):
            with self.subTest(names=names), self.assertRaises(ValueError):
                qualify_groups(suite(names), io.StringIO())
        unexpected = unittest.TestSuite([*suite(REQUIRED_GROUPS), unittest.FunctionTestCase(lambda: None)])
        with self.assertRaises(ValueError):
            qualify_groups(unexpected, io.StringIO())
        self.assertTrue(qualify_groups(suite(REQUIRED_GROUPS), io.StringIO()).qualification_passed)
        name = "test_" + REQUIRED_GROUPS[0]
        setattr(Fixture, name, lambda self: self.skipTest("fixture"))
        self.assertFalse(qualify_groups(suite(REQUIRED_GROUPS), io.StringIO()).qualification_passed)
        setattr(Fixture, name, lambda self: self.fail("fixture"))
        stopped = qualify_groups(suite(REQUIRED_GROUPS), io.StringIO(), failfast=True)
        self.assertFalse(stopped.qualification_passed)
        self.assertLess(stopped.testsRun, 7)
