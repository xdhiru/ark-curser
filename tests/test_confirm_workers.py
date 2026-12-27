import logging
import os
import unittest
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.handle_trading_posts as h


class TestConfirmWorkers(unittest.TestCase):
    def setUp(self):
        self.tp = h.TradingPost.__new__(h.TradingPost)
        self.tp.logger = logging.getLogger("test-confirm")

    def test_confirmed_when_worker_panel_closes(self):
        captured = {}

        def fake_adaptive_wait(name, validator, **kwargs):
            captured["name"] = name
            captured["validator"] = validator
            captured.update(kwargs)
            return validator()

        with mock.patch.object(h, "tap_coord", return_value=True), \
                mock.patch.object(h, "get_cached_screenshot", return_value=object()), \
                mock.patch.object(h, "is_workers_section_open", return_value=False), \
                mock.patch.object(h, "is_inside_tp", return_value=True), \
                mock.patch.object(h, "adaptive_wait", side_effect=fake_adaptive_wait):
            result = self.tp._confirm_workers()

        self.assertTrue(result)
        self.assertEqual(captured["name"], "worker_confirmation_dialog")
        self.assertEqual(captured["timeout"], h.WORKER_CONFIRM_TIMEOUT)
        self.assertEqual(captured["retry_interval"], h.WORKER_CONFIRM_RETAP_INTERVAL)

    def test_retry_action_retaps_only_when_panel_still_open(self):
        captured = {}

        def fake_adaptive_wait(name, validator, **kwargs):
            captured["validator"] = validator
            captured.update(kwargs)
            return True

        with mock.patch.object(h, "tap_coord", return_value=True) as tap, \
                mock.patch.object(h, "get_cached_screenshot", return_value=object()), \
                mock.patch.object(h, "is_workers_section_open", return_value=True), \
                mock.patch.object(h, "adaptive_wait", side_effect=fake_adaptive_wait):
            result = self.tp._confirm_workers()
            self.assertTrue(result)
            self.assertEqual(tap.call_count, 1)
            self.assertFalse(captured["validator"]())
            self.assertTrue(captured["retry_action"]())
            self.assertEqual(tap.call_count, 2)

        # A closed panel (or missing frame) never triggers another confirm tap.
        with mock.patch.object(h, "tap_coord", return_value=True) as tap, \
                mock.patch.object(h, "get_cached_screenshot", return_value=object()), \
                mock.patch.object(h, "is_workers_section_open", return_value=False), \
                mock.patch.object(h, "is_inside_tp", return_value=True), \
                mock.patch.object(h, "adaptive_wait", side_effect=fake_adaptive_wait):
            self.tp._confirm_workers()
            self.assertTrue(captured["validator"]())
            self.assertFalse(captured["retry_action"]())
            self.assertEqual(tap.call_count, 1)

        with mock.patch.object(h, "tap_coord", return_value=True) as tap, \
                mock.patch.object(h, "get_cached_screenshot", return_value=None), \
                mock.patch.object(h, "is_workers_section_open", return_value=False), \
                mock.patch.object(h, "adaptive_wait", side_effect=fake_adaptive_wait):
            self.tp._confirm_workers()
            self.assertFalse(captured["validator"]())
            self.assertFalse(captured["retry_action"]())
            self.assertEqual(tap.call_count, 1)

    def test_panel_closed_transition_frame_not_accepted_until_tp_interior_visible(self):
        captured = {}

        def fake_adaptive_wait(name, validator, **kwargs):
            captured["validator"] = validator
            return True

        with mock.patch.object(h, "tap_coord", return_value=True), \
                mock.patch.object(h, "get_cached_screenshot", return_value=object()), \
                mock.patch.object(h, "is_workers_section_open", return_value=False), \
                mock.patch.object(h, "is_inside_tp", side_effect=[False, True]), \
                mock.patch.object(h, "adaptive_wait", side_effect=fake_adaptive_wait):
            self.tp._confirm_workers()
            self.assertFalse(captured["validator"]())
            self.assertTrue(captured["validator"]())

    def test_missing_screenshot_is_not_confirmed(self):
        with mock.patch.object(h, "tap_coord", return_value=True), \
                mock.patch.object(h, "get_cached_screenshot", return_value=None), \
                mock.patch.object(h, "is_workers_section_open", return_value=False) as is_open, \
                mock.patch.object(
                    h, "adaptive_wait", side_effect=lambda n, v, **kw: v()
                ):
            self.assertFalse(self.tp._confirm_workers())
            is_open.assert_not_called()

    def test_initial_tap_failure_returns_false(self):
        with mock.patch.object(h, "tap_coord", return_value=False), \
                mock.patch.object(h, "click_template", return_value=(False, 1)), \
                mock.patch.object(h, "adaptive_wait") as wait:
            self.assertFalse(self.tp._confirm_workers())
            wait.assert_not_called()


if __name__ == "__main__":
    unittest.main()
