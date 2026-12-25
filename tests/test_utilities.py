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

from core.utilities import clean_disk_temp, clean_ram, relaunch_as_admin  # noqa: E402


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
        with (
            patch("core.utilities.os.name", "nt"),
            patch("core.utilities.Path", path),
            patch(
                "core.utilities.ctypes.windll",
                MagicMock(shell32=MagicMock(ShellExecuteW=shell)),
                create=True,
            ),
            patch.object(sys, "argv", ["app.py", "--option", "two words"]),
            patch.object(sys, "executable", r"C:\Python\pythonw.exe"),
            patch.object(sys, "frozen", False, create=True),
        ):
            self.assertTrue(relaunch_as_admin())
        self.assertEqual(shell.call_args.args[2], r"C:\Python\pythonw.exe")
        self.assertEqual(
            shell.call_args.args[3],
            r'"C:\Program Files\Sentinel\app.py" --option "two words"',
        )

    def test_relaunch_frozen_does_not_pass_exe_as_script(self):
        shell = MagicMock(return_value=33)
        with (
            patch("core.utilities.os.name", "nt"),
            patch(
                "core.utilities.ctypes.windll",
                MagicMock(shell32=MagicMock(ShellExecuteW=shell)),
                create=True,
            ),
            patch.object(sys, "argv", ["SentinelAI.exe", "--option", "two words"]),
            patch.object(
                sys, "executable", r"C:\Program Files\Sentinel\SentinelAI.exe"
            ),
            patch.object(sys, "frozen", True, create=True),
        ):
            self.assertTrue(relaunch_as_admin())
        self.assertEqual(shell.call_args.args[3], '--option "two words"')

    def test_relaunch_as_admin_failure_paths_and_empty_argv(self):
        from ctypes import wintypes

        shell_fail = MagicMock(return_value=5)  # SE_ERR_ACCESSDENIED (<= 32)
        path = MagicMock()
        path.return_value.resolve.return_value = "app.py"
        with (
            patch("core.utilities.os.name", "nt"),
            patch("core.utilities.Path", path),
            patch(
                "core.utilities.ctypes.windll",
                MagicMock(shell32=MagicMock(ShellExecuteW=shell_fail)),
                create=True,
            ),
            patch.object(sys, "argv", ["app.py"]),
            patch.object(sys, "frozen", False, create=True),
        ):
            self.assertFalse(relaunch_as_admin())
            self.assertEqual(shell_fail.restype, wintypes.HINSTANCE)

        shell_ok = MagicMock(return_value=33)
        with (
            patch("core.utilities.os.name", "nt"),
            patch("core.utilities.Path", path),
            patch(
                "core.utilities.ctypes.windll",
                MagicMock(shell32=MagicMock(ShellExecuteW=shell_ok)),
                create=True,
            ),
            patch.object(sys, "argv", []),
            patch.object(sys, "frozen", False, create=True),
        ):
            self.assertFalse(relaunch_as_admin())
            shell_ok.assert_not_called()

    def test_clean_disk_temp_skips_reparse_points(self):
        import stat
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            reparse_file = Path(tmp) / "junction.tmp"
            reparse_file.write_bytes(b"data")
            fake_stat = MagicMock(
                st_mode=stat.S_IFREG | 0o644,
                st_mtime=0.0,
                st_size=4,
                st_file_attributes=getattr(
                    stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400
                ),
            )
            fake_item = MagicMock()
            fake_item.lstat.return_value = fake_stat
            fake_path = MagicMock()
            fake_path.exists.return_value = True
            fake_path.glob.return_value = [fake_item]
            with patch("core.utilities.Path", return_value=fake_path):
                ok, _, freed = clean_disk_temp()
            self.assertTrue(ok)
            self.assertEqual(freed, 0.0)
            fake_item.unlink.assert_not_called()


if __name__ == "__main__":
    unittest.main()
