import base64
import json
import re
import shlex
import unittest

from core.platform_support import host_command


class PlatformTests(unittest.TestCase):
    def test_posix_handoff_round_trips(self):
        argv = ["/path with spaces/python", "script", "quote'\"", "a\nb", ""]
        self.assertEqual(shlex.split(host_command(argv, windows=False)), argv)

    def test_powershell_handoff_preserves_opaque_arguments(self):
        argv = ["C:\\O’Neil's Files\\python.exe", "C:\\‘script’ path.py",
                "$x; ` \"'", "é\nsecond line", "trailing\\"]
        command = host_command(argv, windows=True)
        self.assertNotIn("O’Neil", command)
        executable, bridge, encoded = re.findall(r"'([A-Za-z0-9+/=]+)'", command)
        self.assertEqual(base64.b64decode(executable).decode(), argv[0])
        self.assertEqual(base64.b64decode(bridge).decode(), argv[1])
        self.assertEqual(json.loads(base64.b64decode(encoded)), argv[2:])
