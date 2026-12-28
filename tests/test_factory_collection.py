import os
import unittest
from unittest import mock

import numpy as np

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.factory_collection as fc


BELL_MATCH = {"x": 1804, "y": 132, "confidence": 1.0}
FACTORY_MATCH = {"x": 279, "y": 1037, "confidence": 1.0}
TP_MATCH = {"x": 523, "y": 1037, "confidence": 1.0}
SHIFTED_TP_MATCH = {"x": 279, "y": 1037, "confidence": 1.0}


class TestNotificationCollectionFlow(unittest.TestCase):
    def setUp(self):
        self.reach_base = self._start(
            "tasks.factory_collection.reach_base", return_value=True
        )
        self.get_shot = self._start(
            "tasks.factory_collection.get_cached_screenshot", return_value=object()
        )
        self.find_best = self._start(
            "tasks.factory_collection.find_best_match", return_value=BELL_MATCH
        )
        self.adb_tap = self._start(
            "tasks.factory_collection.adb_tap", return_value=True
        )
        self.wait_until = self._start(
            "tasks.factory_collection.wait_until", return_value=True
        )
        self.tp_match = self._start(
            "tasks.factory_collection._tp_notification_match", return_value=None
        )
        self.factory_match = self._start(
            "tasks.factory_collection.factory_notification_match",
            return_value=FACTORY_MATCH,
        )
        self.factory_absent = self._start(
            "tasks.factory_collection._factory_icon_absent_stable",
            return_value=True,
        )
        self.tp_absent = self._start(
            "tasks.factory_collection._tp_icon_absent_stable",
            return_value=True,
        )
        self.close_panel = self._start(
            "tasks.factory_collection._close_notification_panel"
        )

    def _start(self, target, **kwargs):
        patcher = mock.patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_collects_factory_icon_only_after_opening_bell(self):
        result = fc.collect_factory_products()

        self.assertTrue(result)
        self.assertTrue(result.success)
        self.assertTrue(result.factory_collected)
        self.assertFalse(result.tp_orders_collected)
        self.reach_base.assert_called_once()
        self.find_best.assert_called_once()
        self.assertEqual(self.find_best.call_args.args[1], fc.BELL_TEMPLATE)
        self.assertEqual(
            self.adb_tap.call_args_list,
            [
                mock.call(BELL_MATCH["x"], BELL_MATCH["y"]),
                mock.call(FACTORY_MATCH["x"], FACTORY_MATCH["y"]),
            ],
        )
        self.factory_absent.assert_called_once_with(fc.VERIFY_TIMEOUT)
        self.tp_absent.assert_not_called()
        self.close_panel.assert_called_once()

    def test_collects_tp_order_icon_when_only_tp_present(self):
        self.factory_match.return_value = None
        self.tp_match.return_value = TP_MATCH

        result = fc.collect_factory_products()

        self.assertTrue(result)
        self.assertFalse(result.factory_collected)
        self.assertTrue(result.tp_orders_collected)
        self.assertEqual(
            self.adb_tap.call_args_list,
            [
                mock.call(BELL_MATCH["x"], BELL_MATCH["y"]),
                mock.call(TP_MATCH["x"], TP_MATCH["y"]),
            ],
        )
        self.factory_absent.assert_not_called()
        self.tp_absent.assert_called_once_with(fc.VERIFY_TIMEOUT)
        self.close_panel.assert_called_once()

    def test_collects_factory_then_redetects_shifted_tp_icon(self):
        self.tp_match.return_value = SHIFTED_TP_MATCH

        result = fc.collect_factory_products()

        self.assertTrue(result)
        self.assertTrue(result.factory_collected)
        self.assertTrue(result.tp_orders_collected)
        self.assertEqual(
            self.adb_tap.call_args_list,
            [
                mock.call(BELL_MATCH["x"], BELL_MATCH["y"]),
                mock.call(FACTORY_MATCH["x"], FACTORY_MATCH["y"]),
                mock.call(SHIFTED_TP_MATCH["x"], SHIFTED_TP_MATCH["y"]),
            ],
        )
        self.factory_absent.assert_called_once_with(fc.VERIFY_TIMEOUT)
        self.tp_absent.assert_called_once_with(fc.VERIFY_TIMEOUT)
        self.close_panel.assert_called_once()

    def test_no_notifications_is_clean_noop(self):
        self.factory_match.return_value = None
        self.tp_match.return_value = None

        result = fc.collect_factory_products()

        self.assertTrue(result)
        self.assertFalse(result.factory_collected)
        self.assertFalse(result.tp_orders_collected)
        self.assertEqual(
            self.adb_tap.call_args_list,
            [mock.call(BELL_MATCH["x"], BELL_MATCH["y"])],
        )
        self.factory_absent.assert_not_called()
        self.tp_absent.assert_not_called()
        self.close_panel.assert_called_once()

    def test_factory_icon_remaining_retries_then_fails(self):
        self.factory_absent.return_value = False
        self.tp_match.return_value = None

        result = fc.collect_factory_products()

        self.assertFalse(result)
        self.assertFalse(result.factory_collected)
        self.assertFalse(result.tp_orders_collected)
        self.assertEqual(
            self.adb_tap.call_args_list,
            [
                mock.call(BELL_MATCH["x"], BELL_MATCH["y"]),
                mock.call(FACTORY_MATCH["x"], FACTORY_MATCH["y"]),
                mock.call(FACTORY_MATCH["x"], FACTORY_MATCH["y"]),
            ],
        )
        self.assertEqual(self.factory_absent.call_count, fc.TAP_ATTEMPTS)
        self.close_panel.assert_called_once()

    def test_tp_icon_remaining_retries_then_fails(self):
        self.factory_match.return_value = None
        self.tp_match.return_value = TP_MATCH
        self.tp_absent.return_value = False

        result = fc.collect_factory_products()

        self.assertFalse(result)
        self.assertFalse(result.factory_collected)
        self.assertFalse(result.tp_orders_collected)
        self.assertEqual(
            self.adb_tap.call_args_list,
            [
                mock.call(BELL_MATCH["x"], BELL_MATCH["y"]),
                mock.call(TP_MATCH["x"], TP_MATCH["y"]),
                mock.call(TP_MATCH["x"], TP_MATCH["y"]),
            ],
        )
        self.assertEqual(self.tp_absent.call_count, fc.TAP_ATTEMPTS)
        self.close_panel.assert_called_once()

    def test_missing_bell_skips_without_tap(self):
        self.find_best.return_value = None

        result = fc.collect_factory_products()

        self.assertFalse(result)
        self.adb_tap.assert_not_called()
        self.close_panel.assert_not_called()

    def test_reach_base_failure_skips_without_tap(self):
        self.reach_base.return_value = False

        result = fc.collect_factory_products()

        self.assertFalse(result)
        self.find_best.assert_not_called()
        self.adb_tap.assert_not_called()
        self.close_panel.assert_not_called()

    def test_panel_not_opening_skips_without_close(self):
        self.wait_until.return_value = False

        result = fc.collect_factory_products()

        self.assertFalse(result)
        self.adb_tap.assert_called_once_with(BELL_MATCH["x"], BELL_MATCH["y"])
        self.close_panel.assert_not_called()

    def test_panel_closed_even_if_collection_raises(self):
        self.factory_match.side_effect = RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            fc.collect_factory_products()

        self.close_panel.assert_called_once()


class TestNotificationCollectionHelpers(unittest.TestCase):
    def test_close_notification_panel_taps_fixed_button_when_visible(self):
        with mock.patch.object(
            fc, "get_cached_screenshot", return_value=object()
        ), mock.patch.object(
            fc, "notification_panel_visible", return_value=True
        ), mock.patch.object(
            fc, "tap_coord", return_value=False
        ) as tap_coord, mock.patch.object(
            fc, "adb_tap", return_value=True
        ) as adb_tap, mock.patch.object(
            fc, "wait_until", return_value=True
        ):
            fc._close_notification_panel()

        tap_coord.assert_called_once_with("base_notification_button")
        adb_tap.assert_called_once_with(fc.BELL_BUTTON[0], fc.BELL_BUTTON[1])

    def test_close_notification_panel_noop_when_not_visible(self):
        with mock.patch.object(
            fc, "get_cached_screenshot", return_value=object()
        ), mock.patch.object(
            fc, "notification_panel_visible", return_value=False
        ), mock.patch.object(fc, "tap_coord") as tap_coord, mock.patch.object(
            fc, "adb_tap"
        ) as adb_tap:
            fc._close_notification_panel()

        tap_coord.assert_not_called()
        adb_tap.assert_not_called()

    def test_notification_panel_visible_detects_dark_bottom_strip(self):
        bright = np.full((1080, 1920, 3), 220, dtype=np.uint8)
        self.assertFalse(fc.notification_panel_visible(bright))

        dark = bright.copy()
        dark[fc.NOTIFICATION_BAR_REGION[1]:, :] = 25
        self.assertTrue(fc.notification_panel_visible(dark))

        with mock.patch.object(fc, "get_cached_screenshot", return_value=None):
            self.assertFalse(fc.notification_panel_visible())

    def test_factory_match_is_none_without_screenshot(self):
        self.assertIsNone(fc.factory_notification_match(None))

    def test_tp_match_warns_once_when_template_missing(self):
        fc._TEMPLATE_WARNED.discard(fc.TP_TEMPLATE)
        with mock.patch.object(fc, "template_available", return_value=False), \
                mock.patch.object(fc.logger, "warning") as warning:
            self.assertIsNone(fc._tp_notification_match(object()))
            self.assertIsNone(fc._tp_notification_match(object()))
        warning.assert_called_once()
        fc._TEMPLATE_WARNED.discard(fc.TP_TEMPLATE)


if __name__ == "__main__":
    unittest.main()
