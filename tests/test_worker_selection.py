import logging
import os
import re
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.handle_trading_posts as h
from utils.adaptive_waits import WaitOptimizer

ROOT = Path(__file__).resolve().parents[1]


class TestSelectVisibleTargetsRetry(unittest.TestCase):
    def setUp(self):
        self.tp = h.TradingPost.__new__(h.TradingPost)
        self.tp.logger = logging.getLogger("test-selection")

    def test_dropped_tap_is_retapped_until_verified(self):
        selected = set()
        tap_calls = []

        def fake_tap(x, y):
            tap_calls.append((x, y))
            # Simulate first tap dropped, second registered
            if len(tap_calls) >= 2:
                selected.add(x)
            return True

        def fake_get(force_fresh=False):
            return set(selected)

        def fake_selected(frame, match):
            return match["x"] in frame

        wait_calls = []

        def fake_adaptive(name, validator, timeout=None, **kwargs):
            wait_calls.append(name)
            return validator()

        match = {"x": 712, "y": 505}
        with mock.patch.object(h, "adb_tap", side_effect=fake_tap), \
                mock.patch.object(h, "get_cached_screenshot", side_effect=fake_get), \
                mock.patch.object(h, "is_worker_card_selected", side_effect=fake_selected), \
                mock.patch.object(h, "adaptive_wait", side_effect=fake_adaptive), \
                mock.patch.object(h.time, "sleep"):
            confirmed = self.tp._select_visible_targets([("Proviso", "tpl", match)], set())

        self.assertEqual(confirmed, {"Proviso"})
        self.assertEqual(len(tap_calls), 2)
        self.assertEqual(wait_calls, ["worker_selection_feedback", "worker_selection_feedback"])

    def test_already_selected_card_is_not_toggled_off(self):
        match = {"x": 712, "y": 505}
        frame = {712}
        with mock.patch.object(h, "adb_tap") as tap, \
                mock.patch.object(h, "is_worker_card_selected", side_effect=lambda f, m: m["x"] in f), \
                mock.patch.object(h, "adaptive_wait") as wait:
            confirmed = self.tp._select_visible_targets([("Proviso", "tpl", match)], frame)
        self.assertEqual(confirmed, {"Proviso"})
        tap.assert_not_called()
        wait.assert_not_called()

    def test_exhausted_attempts_reports_unconfirmed(self):
        taps = []
        with mock.patch.object(h, "adb_tap", side_effect=lambda x, y: taps.append((x, y)) or True), \
                mock.patch.object(h, "get_cached_screenshot", return_value=set()), \
                mock.patch.object(h, "is_worker_card_selected", return_value=False), \
                mock.patch.object(h, "adaptive_wait", side_effect=lambda n, v, **kw: v()), \
                mock.patch.object(h.time, "sleep"):
            confirmed = self.tp._select_visible_targets(
                [("Proviso", "tpl", {"x": 712, "y": 505})], set()
            )
        self.assertEqual(confirmed, set())
        self.assertEqual(len(taps), h.WORKER_SELECTION_MAX_ATTEMPTS)

    def test_failed_visible_selection_does_not_scroll(self):
        tp = self.tp
        with mock.patch.object(h, "get_cached_screenshot", return_value=object()), \
                mock.patch.object(h, "find_templates_in_region", return_value={"tpl": {"x": 1, "y": 505}}), \
                mock.patch.object(tp, "_select_visible_targets", return_value=set()), \
                mock.patch.object(h, "slow_swipe_left") as swipe:
            ok = tp._select_known_targets([("Proviso", "tpl")])
        self.assertFalse(ok)
        swipe.assert_not_called()

    def test_select_workers_aborts_when_category_switch_fails(self):
        tp = self.tp
        with mock.patch.object(tp, "_sort_workers"), \
                mock.patch.object(tp, "_tap_category", return_value=False), \
                mock.patch.object(tp, "_select_known_targets") as select_targets:
            ok = tp._select_workers(["Proviso", "Quartz", "Tequila"])
        self.assertFalse(ok)
        select_targets.assert_not_called()

    def test_select_workers_aborts_when_worker_not_selected(self):
        tp = self.tp
        with mock.patch.object(tp, "_sort_workers"), \
                mock.patch.object(tp, "_tap_category", return_value=True), \
                mock.patch.object(h, "static_wait"), \
                mock.patch.object(tp, "_select_known_targets", return_value=False):
            ok = tp._select_workers(["Proviso", "Quartz", "Tequila"])
        self.assertFalse(ok)

    def test_deselect_all_uses_adaptive_wait_and_retaps(self):
        tp = self.tp
        state = {"selected": True}
        frames = [True, True, False]
        wait_captured = {}

        def fake_any(frame):
            return state["selected"]

        def fake_adaptive(name, validator, **kwargs):
            wait_captured["name"] = name
            wait_captured.update(kwargs)
            # retry action should clear selection once called
            kwargs["retry_action"]()
            state["selected"] = False
            return validator()

        with mock.patch.object(h, "tap_coord", return_value=True) as tap, \
                mock.patch.object(h, "get_cached_screenshot", return_value=object()), \
                mock.patch.object(h, "any_worker_card_selected", side_effect=fake_any), \
                mock.patch.object(h, "adaptive_wait", side_effect=fake_adaptive):
            ok = tp._deselect_all_workers()
        self.assertTrue(ok)
        self.assertGreaterEqual(tap.call_count, 1)
        self.assertEqual(wait_captured["name"], "worker_deselect_all")
        self.assertEqual(wait_captured["timeout"], h.WORKER_DESELECT_TIMEOUT)

    def test_deselect_all_skips_tap_when_none_selected(self):
        tp = self.tp
        with mock.patch.object(h, "get_cached_screenshot", return_value=object()), \
                mock.patch.object(h, "any_worker_card_selected", return_value=False), \
                mock.patch.object(h, "tap_coord") as tap, \
                mock.patch.object(h, "adaptive_wait") as wait:
            self.assertTrue(tp._deselect_all_workers())
        tap.assert_not_called()
        wait.assert_not_called()


class TestWaitAudit(unittest.TestCase):
    CLOSED_LOOP_KEYS = {
        "base_transition",
        "base_overview_load",
        "tp_interior_load",
        "tp_workers_section_load",
        "worker_selection_feedback",
        "worker_deselect_all",
        "worker_confirmation_dialog",
        "drone_animation",
        "login_sequence",
    }
    UNUSED_KEYS = {
        "tp_entry_dialog",
        "order_check",
        "template_check_interval",
        "pre_template_search",
        "timer_read_delay",
    }

    def test_closed_loop_waits_are_not_in_static_wait_table(self):
        defaults = WaitOptimizer().default_waits
        for key in self.CLOSED_LOOP_KEYS | self.UNUSED_KEYS:
            with self.subTest(key=key):
                self.assertNotIn(key, defaults)

    def test_all_literal_static_wait_and_timing_keys_are_registered(self):
        defaults = WaitOptimizer().default_waits
        src_files = list((ROOT / "tasks").glob("*.py")) + list((ROOT / "utils").glob("*.py"))
        static_keys = set()
        timing_keys = set()
        for path in src_files:
            text = path.read_text(encoding="utf-8")
            static_keys.update(re.findall(r'static_wait\(\s*["\']([a-z_]+)["\']', text))
            timing_keys.update(re.findall(r'timing_key\s*=\s*["\']([a-z_]+)["\']', text))
        for key in sorted(static_keys):
            with self.subTest(kind="static_wait", key=key):
                self.assertIn(key, defaults)
        for key in sorted(timing_keys):
            with self.subTest(kind="timing_key", key=key):
                self.assertIn(key, defaults)

    def test_obsolete_saved_keys_are_ignored_on_load(self):
        import pickle
        import tempfile

        opt = WaitOptimizer.__new__(WaitOptimizer)
        opt.logger = logging.getLogger("test-waits")
        opt.default_waits = {"post_click_wait": 0.3}
        opt.history = {}
        opt.convergence_data = {}
        fd, path = tempfile.mkstemp(suffix="_obsolete_wait_tmp.pkl")
        os.close(fd)
        opt.save_file = path
        try:
            with open(opt.save_file, "wb") as f:
                pickle.dump({
                    "waits": {"post_click_wait": 0.12, "worker_confirmation_dialog": 0.01},
                    "history": {"worker_confirmation_dialog": []},
                    "convergence": {},
                }, f)
            opt._load_saved_waits()
        finally:
            try:
                os.remove(opt.save_file)
            except OSError:
                pass
        self.assertEqual(opt.default_waits, {"post_click_wait": 0.12})
        self.assertNotIn("worker_confirmation_dialog", opt.history)


if __name__ == "__main__":
    unittest.main()
