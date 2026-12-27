import os
import subprocess
import unittest
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import utils.adb as adb


class TestAdbResultPropagation(unittest.TestCase):
    def test_adb_run_checked_reports_timeout_failure(self):
        with mock.patch.object(adb.subprocess, "run", side_effect=subprocess.TimeoutExpired("adb", 1)):
            ok, output = adb.adb_run_checked(["adb", "devices"])
        self.assertFalse(ok)
        self.assertEqual(output, b"")

    def test_adb_tap_returns_false_when_command_times_out(self):
        with mock.patch.object(adb.subprocess, "run", side_effect=subprocess.TimeoutExpired("adb", 1)), \
                mock.patch.object(adb, "clear_screenshot_cache") as clear:
            self.assertFalse(adb.adb_tap(10, 20))
            clear.assert_called_once()

    def test_adb_tap_returns_true_on_success(self):
        completed = subprocess.CompletedProcess(["adb"], 0, stdout=b"", stderr=b"")
        with mock.patch.object(adb.subprocess, "run", return_value=completed), \
                mock.patch.object(adb, "clear_screenshot_cache") as clear:
            self.assertTrue(adb.adb_tap(10, 20))
            clear.assert_called_once()

    def test_adb_swipe_and_back_return_command_status(self):
        with mock.patch.object(adb.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "adb")):
            self.assertFalse(adb.adb_swipe(0, 0, 1, 1))
            self.assertFalse(adb.adb_back_key())
        completed = subprocess.CompletedProcess(["adb"], 0, stdout=b"", stderr=b"")
        with mock.patch.object(adb.subprocess, "run", return_value=completed):
            self.assertTrue(adb.adb_swipe(0, 0, 1, 1))
            self.assertTrue(adb.adb_back_key())

    def test_device_ready_matches_exact_device(self):
        fake = subprocess.CompletedProcess(["adb"], 0, stdout=b"List of devices attached\n127.0.0.1:5555\tdevice\n", stderr=b"")
        with mock.patch.object(adb, "DEVICE_IP", "127.0.0.1:5555"), \
                mock.patch.object(adb.subprocess, "run", return_value=fake):
            self.assertTrue(adb.adb_is_device_ready())

        fake_other = subprocess.CompletedProcess(["adb"], 0, stdout=b"List of devices attached\n127.0.0.1:9999\tdevice\n", stderr=b"")
        with mock.patch.object(adb, "DEVICE_IP", "127.0.0.1:5555"), \
                mock.patch.object(adb.subprocess, "run", return_value=fake_other):
            self.assertFalse(adb.adb_is_device_ready())


if __name__ == "__main__":
    unittest.main()
