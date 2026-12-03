"""
tests/test_utilities.py - Unit tests for Sentinel AI system utilities.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.utilities import clean_disk_temp, clean_ram, relaunch_as_admin


class TestUtilities(unittest.TestCase):

    @unittest.skipUnless(
        os.environ.get("SENTINEL_RUN_DESTRUCTIVE_TESTS") == "1",
        "destructive: cleans the machine's real temp directory; "
        "set SENTINEL_RUN_DESTRUCTIVE_TESTS=1 to run it",
    )
    def test_clean_disk_temp_execution(self):
        success, msg, freed = clean_disk_temp()
        self.assertTrue(success)
        self.assertIn("Cleaned", msg)
        self.assertGreaterEqual(freed, 0.0)

    @patch("os.name", "posix")
    def test_clean_ram_posix_fallback(self):
        success, msg, freed = clean_ram()
        self.assertFalse(success)
        self.assertIn("requires Windows", msg)
        self.assertEqual(freed, 0.0)

    @patch("os.name", "posix")
    def test_relaunch_as_admin_non_nt(self):
        res = relaunch_as_admin()
        self.assertFalse(res)

    def test_relaunch_source_preserves_script_and_arguments(self):
        shell = MagicMock(return_value=33)
        path = MagicMock()
        path.return_value.resolve.return_value = r"C:\Program Files\Sentinel\app.py"
        with patch("core.utilities.os.name", "nt"), \
             patch("core.utilities.Path", path), \
             patch("core.utilities.ctypes.windll", MagicMock(shell32=MagicMock(ShellExecuteW=shell)), create=True), \
             patch.object(sys, "argv", ["app.py", "--option", "two words"]), \
             patch.object(sys, "executable", r"C:\Python\pythonw.exe"), \
             patch.object(sys, "frozen", False, create=True):
            self.assertTrue(relaunch_as_admin())
        self.assertEqual(shell.call_args.args[2], r"C:\Python\pythonw.exe")
        self.assertEqual(shell.call_args.args[3], r'"C:\Program Files\Sentinel\app.py" --option "two words"')

    def test_relaunch_frozen_does_not_pass_exe_as_script(self):
        shell = MagicMock(return_value=33)
        with patch("core.utilities.os.name", "nt"), \
             patch("core.utilities.ctypes.windll", MagicMock(shell32=MagicMock(ShellExecuteW=shell)), create=True), \
             patch.object(sys, "argv", ["SentinelAI.exe", "--option", "two words"]), \
             patch.object(sys, "executable", r"C:\Program Files\Sentinel\SentinelAI.exe"), \
             patch.object(sys, "frozen", True, create=True):
            self.assertTrue(relaunch_as_admin())
        self.assertEqual(shell.call_args.args[3], '--option "two words"')


if __name__ == "__main__":
    unittest.main()
