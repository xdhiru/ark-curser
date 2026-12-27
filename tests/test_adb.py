import os
import subprocess
import unittest
from unittest import mock

import numpy as np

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

    def test_swipe_helpers_report_adb_failure(self):
        with mock.patch.object(adb, "adb_swipe", return_value=False), \
                mock.patch.object(adb.wait_optimizer, "static_wait"):
            self.assertFalse(adb.swipe_left())
            self.assertFalse(adb.swipe_right())
            self.assertFalse(adb.slow_swipe_left())
        with mock.patch.object(adb, "adb_swipe", return_value=True), \
                mock.patch.object(adb.wait_optimizer, "static_wait"):
            self.assertTrue(adb.swipe_left())
            self.assertTrue(adb.swipe_right())
            self.assertTrue(adb.slow_swipe_left())

    def test_device_ready_matches_exact_device(self):
        fake = subprocess.CompletedProcess(["adb"], 0, stdout=b"List of devices attached\n127.0.0.1:5555\tdevice\n", stderr=b"")
        with mock.patch.object(adb, "DEVICE_IP", "127.0.0.1:5555"), \
                mock.patch.object(adb.subprocess, "run", return_value=fake):
            self.assertTrue(adb.adb_is_device_ready())

        fake_other = subprocess.CompletedProcess(["adb"], 0, stdout=b"List of devices attached\n127.0.0.1:9999\tdevice\n", stderr=b"")
        with mock.patch.object(adb, "DEVICE_IP", "127.0.0.1:5555"), \
                mock.patch.object(adb.subprocess, "run", return_value=fake_other):
            self.assertFalse(adb.adb_is_device_ready())


class TestRawScreencapValidation(unittest.TestCase):
    def _header(self, width, height, colorspace=True):
        raw = bytearray()
        raw += int(width).to_bytes(4, "little")
        raw += int(height).to_bytes(4, "little")
        raw += (1).to_bytes(4, "little")
        if colorspace:
            raw += (0).to_bytes(4, "little")
        return bytes(raw)

    def test_rejects_bad_header_size(self):
        data = self._header(1920, 1080, colorspace=False) + b"\x00" * 2 + b"\x00" * (1920 * 1080 * 4)
        self.assertIsNone(adb._decode_raw_screencap(data))

    def test_rejects_non_target_resolution(self):
        data = self._header(1280, 720) + b"\x00" * (1280 * 720 * 4)
        self.assertIsNone(adb._decode_raw_screencap(data))

    def test_decodes_target_resolution_with_12_or_16_byte_header(self):
        for colorspace in (False, True):
            data = self._header(1920, 1080, colorspace=colorspace) + b"\x00" * (1920 * 1080 * 4)
            frame = adb._decode_raw_screencap(data)
            self.assertIsNotNone(frame)
            self.assertEqual(frame.shape, (1080, 1920, 3))

    def test_png_rejects_non_target_resolution(self):
        import cv2

        bad = np.zeros((720, 1280, 3), dtype=np.uint8)
        ok, encoded = cv2.imencode(".png", bad)
        self.assertTrue(ok)
        self.assertIsNone(adb._decode_png(encoded.tobytes()))

    def test_png_decodes_target_resolution(self):
        import cv2

        good = np.zeros((1080, 1920, 3), dtype=np.uint8)
        ok, encoded = cv2.imencode(".png", good)
        self.assertTrue(ok)
        frame = adb._decode_png(encoded.tobytes())
        self.assertIsNotNone(frame)
        self.assertEqual(frame.shape, (1080, 1920, 3))


class TestAutoCaptureFrameTime(unittest.TestCase):
    def test_uses_chosen_frames_timestamp_not_total_benchmark(self):
        class Clock:
            now = 0.0

            def time(self):
                return 100.0 + self.now

            def monotonic(self):
                return self.now

        clock = Clock()
        frames = {
            "raw_gzip": np.zeros((4, 4, 3), dtype=np.uint8),
            "png": np.ones((4, 4, 3), dtype=np.uint8),
            "original": adb._SCREENCAP_METHOD,
        }

        def fake_capture(method):
            clock.now += 0.1 if method == "raw_gzip" else 0.5
            return frames[method]

        try:
            adb._SCREENCAP_METHOD = "auto"
            adb.clear_screenshot_cache()
            with mock.patch.object(adb, "time", clock), \
                    mock.patch.object(adb, "_capture_by_method", side_effect=fake_capture):
                result = adb.get_cached_screenshot(force_fresh=True)
            self.assertIs(result, frames["raw_gzip"])
            self.assertEqual(adb._SCREENCAP_METHOD, "raw_gzip")
            self.assertAlmostEqual(adb.get_last_capture_wall_time(), 100.1, places=5)
        finally:
            adb._SCREENCAP_METHOD = frames["original"]
            adb.clear_screenshot_cache()


if __name__ == "__main__":
    unittest.main()
