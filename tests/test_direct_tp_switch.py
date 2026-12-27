import os
import unittest
from unittest import mock

import numpy as np

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

from tasks import navigation as nav
from tasks import handle_trading_posts as h


def make_tp_detail_frame(active_rows=(), header_id=1):
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    # inactive sidebar rows are dark gray
    for _, cy in nav.TP_SIDEBAR_TAB_POSITIONS:
        frame[cy - 45:cy + 45, 0:335] = (36, 36, 36)
    # selected tab has cyan fill on its number box
    for row_id in active_rows:
        _, cy = nav.TP_SIDEBAR_TAB_POSITIONS[row_id - 1]
        frame[cy - 45:cy + 45, 0:100] = (245, 170, 0)
    # header room ID differs per trading post (B101/B201/...)
    x1, y1, x2, y2 = nav.TP_HEADER_ID_REGION
    frame[y1:y2, x1:x2] = 0
    frame[y1:y2, x1:x1 + 40 * header_id] = 255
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

        with mock.patch.object(nav, "get_cached_screenshot", return_value=frame):
            self.assertEqual(nav.get_active_tp_sidebar_tab(), 2)
            self.assertIsNone(nav.get_active_tp_sidebar_tab(make_tp_detail_frame(active_rows=())))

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
        state = {"frame": make_tp_detail_frame(active_rows=(2,), header_id=2)}
        taps = []

        def fake_tap(x, y):
            taps.append((x, y))
            state["frame"] = make_tp_detail_frame(active_rows=(1,), header_id=1)
            return True

        with mock.patch.object(nav, "get_cached_screenshot", side_effect=lambda *a, **k: state["frame"]), \
                mock.patch.object(nav, "template_present", return_value=True), \
                mock.patch.object(nav, "is_workers_section_open", return_value=False), \
                mock.patch.object(nav, "adb_tap", side_effect=fake_tap), \
                mock.patch.object(nav, "read_timer_digits_from_region", return_value=120), \
                mock.patch.object(nav, "TP_DIRECT_SWITCH_SETTLE", 0.0), \
                mock.patch.object(nav, "adaptive_wait", side_effect=lambda name, fn, **kw: fn()):
            self.assertTrue(nav.switch_tp_from_detail(1))

        self.assertEqual(taps, [nav.TP_SIDEBAR_TAB_POSITIONS[0]])

    def test_switch_waits_for_fresh_readable_timer_after_header_change(self):
        state = {"frame": make_tp_detail_frame(active_rows=(2,), header_id=2)}
        timer_ready = {"value": None}
        taps = []

        def fake_tap(x, y):
            taps.append((x, y))
            state["frame"] = make_tp_detail_frame(active_rows=(1,), header_id=1)
            return True

        def fake_wait(name, fn, **kw):
            # Phase 1 succeeds on the new header/tab frame.
            if name == "tp_direct_switch":
                return fn()
            # Phase 2 still sees no readable timer -> must not accept yet.
            self.assertFalse(fn())
            timer_ready["value"] = 120
            return fn()

        with mock.patch.object(nav, "get_cached_screenshot", side_effect=lambda *a, **k: state["frame"]), \
                mock.patch.object(nav, "template_present", return_value=True), \
                mock.patch.object(nav, "is_workers_section_open", return_value=False), \
                mock.patch.object(nav, "adb_tap", side_effect=fake_tap), \
                mock.patch.object(nav, "read_timer_digits_from_region", side_effect=lambda *a, **k: timer_ready["value"]), \
                mock.patch.object(nav, "TP_DIRECT_SWITCH_SETTLE", 0.0), \
                mock.patch.object(nav, "adaptive_wait", side_effect=fake_wait):
            self.assertTrue(nav.switch_tp_from_detail(1))

        self.assertEqual(taps, [nav.TP_SIDEBAR_TAB_POSITIONS[0]])

    def test_switch_rejects_stale_frame_with_old_header(self):
        state = {"frame": make_tp_detail_frame(active_rows=(2,), header_id=2)}
        taps = []

        def fake_tap(x, y):
            taps.append((x, y))
            # highlighted target tab but header still belongs to the previous TP
            state["frame"] = make_tp_detail_frame(active_rows=(1,), header_id=2)
            return True

        with mock.patch.object(nav, "get_cached_screenshot", side_effect=lambda *a, **k: state["frame"]), \
                mock.patch.object(nav, "template_present", return_value=True), \
                mock.patch.object(nav, "is_workers_section_open", return_value=False), \
                mock.patch.object(nav, "adb_tap", side_effect=fake_tap), \
                mock.patch.object(nav, "adaptive_wait", side_effect=lambda name, fn, **kw: fn()):
            self.assertFalse(nav.switch_tp_from_detail(1))

        self.assertEqual(taps, [nav.TP_SIDEBAR_TAB_POSITIONS[0]])

    def test_switch_skips_when_worker_panel_open(self):
        frame = make_tp_detail_frame(active_rows=(2,), header_id=2)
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

    def test_handle_trading_posts_keeps_detail_page_between_initial_tp_scans(self):
        created = []
        base_calls = []

        class _Stop(BaseException):
            pass

        class FakeTPClass:
            _stationed_tp_id = None

            @classmethod
            def reset_state(cls):
                pass

            def __init__(self, x, y, tp_id):
                # Simulate entering the first base card and detecting tab 02.
                self.id = tp_id if tp_id is not None else 2
                created.append((x, y, tp_id, self.id))

            @classmethod
            def initiate_cursing_protocol(cls):
                raise _Stop()

        matches = [
            {"x": 220, "y": 590},
            {"x": 470, "y": 590},
        ]
        with mock.patch.object(h, "TradingPost", FakeTPClass), \
                mock.patch.object(h, "reach_base_left_side", return_value=True), \
                mock.patch.object(h, "find_trading_posts", return_value=matches), \
                mock.patch.object(h, "reach_base", side_effect=lambda: base_calls.append(1)):
            with self.assertRaises(_Stop):
                h.handle_trading_posts()

        # First base card is entered from base and its sidebar tab (02) is
        # detected; the remaining card gets the remaining tab (01) and can
        # initialize via direct switch.
        self.assertEqual(created, [(220, 590, None, 2), (470, 590, 1, 1)])
        self.assertEqual(base_calls, [])


if __name__ == "__main__":
    unittest.main()
