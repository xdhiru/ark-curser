import os
import unittest
from unittest import mock

import numpy as np

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

from tasks import navigation as nav
from tasks import handle_trading_posts as h


def make_tp_detail_frame(active_rows=()):
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    # inactive sidebar rows are dark gray
    for _, cy in nav.TP_SIDEBAR_TAB_POSITIONS:
        frame[cy - 45:cy + 45, 0:335] = (36, 36, 36)
    # selected tab has cyan fill on its number box
    for row_id in active_rows:
        _, cy = nav.TP_SIDEBAR_TAB_POSITIONS[row_id - 1]
        frame[cy - 45:cy + 45, 0:100] = (245, 170, 0)
    return frame


class TestDirectTpSwitch(unittest.TestCase):
    def test_active_tab_detected_by_cyan_number_box(self):
        frame = make_tp_detail_frame(active_rows=(2,))
        self.assertFalse(nav.is_tp_sidebar_tab_selected(frame, 1))
        self.assertTrue(nav.is_tp_sidebar_tab_selected(frame, 2))
        self.assertFalse(nav.is_tp_sidebar_tab_selected(frame, 3))
        self.assertFalse(nav.is_tp_sidebar_tab_selected(frame, 0))
        self.assertFalse(nav.is_tp_sidebar_tab_selected(frame, 99))
        self.assertFalse(nav.is_tp_sidebar_tab_selected(None, 1))

    def test_switch_noop_when_target_already_active(self):
        frame = make_tp_detail_frame(active_rows=(1,))
        with mock.patch.object(nav, "get_cached_screenshot", return_value=frame), \
                mock.patch.object(nav, "template_present", return_value=True), \
                mock.patch.object(nav, "is_workers_section_open", return_value=False), \
                mock.patch.object(nav, "adb_tap") as tap, \
                mock.patch.object(nav, "adaptive_wait") as wait:
            self.assertTrue(nav.switch_tp_from_detail(1))
        tap.assert_not_called()
        wait.assert_not_called()

    def test_switch_taps_tab_and_waits_for_target_highlight(self):
        state = {"frame": make_tp_detail_frame(active_rows=(2,))}
        taps = []

        def fake_tap(x, y):
            taps.append((x, y))
            state["frame"] = make_tp_detail_frame(active_rows=(1,))
            return True

        with mock.patch.object(nav, "get_cached_screenshot", side_effect=lambda *a, **k: state["frame"]), \
                mock.patch.object(nav, "template_present", return_value=True), \
                mock.patch.object(nav, "is_workers_section_open", return_value=False), \
                mock.patch.object(nav, "adb_tap", side_effect=fake_tap), \
                mock.patch.object(nav, "adaptive_wait", side_effect=lambda name, fn, **kw: fn()):
            self.assertTrue(nav.switch_tp_from_detail(1))

        self.assertEqual(taps, [nav.TP_SIDEBAR_TAB_POSITIONS[0]])

    def test_switch_skips_when_worker_panel_open(self):
        frame = make_tp_detail_frame(active_rows=(2,))
        with mock.patch.object(nav, "get_cached_screenshot", return_value=frame), \
                mock.patch.object(nav, "template_present", return_value=True), \
                mock.patch.object(nav, "is_workers_section_open", return_value=True), \
                mock.patch.object(nav, "adb_tap") as tap:
            self.assertFalse(nav.switch_tp_from_detail(1))
        tap.assert_not_called()

    def test_ensure_inside_tp_uses_direct_switch_before_base_navigation(self):
        tp = h.TradingPost.__new__(h.TradingPost)
        tp.id = 1
        tp.x = 0
        tp.y = 0
        import logging
        tp.logger = h.TradingPostAdapter(logging.getLogger("test-direct-switch"), {"tp_id": 1})

        old_stationed = h.TradingPost._stationed_tp_id
        h.TradingPost._stationed_tp_id = 2
        try:
            with mock.patch.object(h, "DIRECT_TP_SWITCH", True), \
                    mock.patch.object(h, "is_workers_section_open", return_value=False), \
                    mock.patch.object(h, "switch_tp_from_detail", return_value=True) as direct, \
                    mock.patch.object(h, "reach_base_left_side") as base:
                with tp._ensure_inside_tp() as ready:
                    self.assertTrue(ready)
                    self.assertEqual(h.TradingPost._stationed_tp_id, 1)
            direct.assert_called_once_with(1)
            base.assert_not_called()
        finally:
            h.TradingPost._stationed_tp_id = old_stationed


if __name__ == "__main__":
    unittest.main()
