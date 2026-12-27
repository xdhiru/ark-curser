import os
import unittest
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.navigation as nav


class TestStateScreenshotRetry(unittest.TestCase):
    def test_login_expired_retries_transient_capture_failure(self):
        frame = object()
        with mock.patch.object(nav, "get_cached_screenshot", side_effect=[None, frame]) as get, \
                mock.patch.object(nav, "template_present", return_value=True) as present, \
                mock.patch.object(nav.time, "sleep"):
            self.assertTrue(nav.is_login_expired())
        self.assertEqual(get.call_count, 2)
        present.assert_called_once_with(frame, "login-expired-prompt")

    def test_inside_tp_retries_briefly_then_reports_false(self):
        with mock.patch.object(nav, "get_cached_screenshot", return_value=None) as get, \
                mock.patch.object(nav.time, "sleep"):
            self.assertFalse(nav.is_inside_tp())
        self.assertEqual(get.call_count, 2)

    def test_state_screenshot_uses_existing_frame_without_retry(self):
        frame = object()
        with mock.patch.object(nav, "get_cached_screenshot", return_value=frame) as get, \
                mock.patch.object(nav.time, "sleep") as sleep:
            self.assertIs(nav._state_screenshot(), frame)
        self.assertEqual(get.call_count, 1)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
