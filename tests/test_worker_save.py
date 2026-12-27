import os
import unittest
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import numpy as np
import tasks.handle_trading_posts as h


class TestSaveProductivityWorkers(unittest.TestCase):
    def _make_tp(self):
        with mock.patch.object(h.TradingPost, "_initialize"):
            return h.TradingPost(1, 1, 1)

    def test_saves_three_distinct_registered_workers(self):
        tp = self._make_tp()
        screenshot = np.zeros((10, 10, 3), dtype=np.uint8)
        regions = [tuple(r) for r in (
            h.SCREEN_COORDS["productivity_worker_1_region"],
            h.SCREEN_COORDS["productivity_worker_2_region"],
            h.SCREEN_COORDS["productivity_worker_3_region"],
        )]

        def fake_find(_shot, names, region=None, threshold=0.78):
            region = tuple(region)
            idx = regions.index(region)
            names_by_slot = ["Proviso", "Quartz", "Tequila"]
            tpl = h.WorkerConfig.WORKERS[names_by_slot[idx]][1]
            return {tpl: {"x": 1, "y": 1, "confidence": 0.99}}

        with mock.patch.object(h, "get_cached_screenshot", return_value=screenshot), \
                mock.patch.object(h, "find_templates_in_region", side_effect=fake_find):
            ok, _ = tp._save_productivity_workers()

        self.assertTrue(ok)
        self.assertEqual(tp.productivity_workers, ["Proviso", "Quartz", "Tequila"])

    def test_duplicate_slot_aborts_instead_of_saving_duplicate(self):
        tp = self._make_tp()
        screenshot = np.zeros((10, 10, 3), dtype=np.uint8)
        regions = [tuple(r) for r in (
            h.SCREEN_COORDS["productivity_worker_1_region"],
            h.SCREEN_COORDS["productivity_worker_2_region"],
            h.SCREEN_COORDS["productivity_worker_3_region"],
        )]

        def fake_find(_shot, names, region=None, threshold=0.78):
            region = tuple(region)
            idx = regions.index(region)
            names_by_slot = ["Proviso", "Proviso", "Quartz"]
            tpl = h.WorkerConfig.WORKERS[names_by_slot[idx]][1]
            return {tpl: {"x": 1, "y": 1, "confidence": 0.99}}

        with mock.patch.object(h, "get_cached_screenshot", return_value=screenshot), \
                mock.patch.object(h, "find_templates_in_region", side_effect=fake_find), \
                mock.patch.object(h, "read_text_from_image", return_value=None):
            ok, _ = tp._save_productivity_workers()

        self.assertFalse(ok)
        self.assertEqual(tp.productivity_workers, [])

    def test_ambiguous_scores_fall_back_to_ocr_and_abort_when_unrecognized(self):
        tp = self._make_tp()
        screenshot = np.zeros((10, 10, 3), dtype=np.uint8)
        calls = {"n": 0}

        def fake_find(_shot, names, region=None, threshold=0.78):
            calls["n"] += 1
            return {
                "char-name-proviso": {"x": 1, "y": 1, "confidence": 0.90},
                "char-name-quartz": {"x": 1, "y": 1, "confidence": 0.89},
            }

        with mock.patch.object(h, "get_cached_screenshot", return_value=screenshot), \
                mock.patch.object(h, "find_templates_in_region", side_effect=fake_find), \
                mock.patch.object(h, "read_text_from_image", return_value="N0nsenseName"):
            ok, _ = tp._save_productivity_workers()

        self.assertFalse(ok)
        self.assertEqual(tp.productivity_workers, [])

    def test_unrecognized_ocr_never_stored_raw(self):
        tp = self._make_tp()
        screenshot = np.zeros((10, 10, 3), dtype=np.uint8)

        with mock.patch.object(h, "get_cached_screenshot", return_value=screenshot), \
                mock.patch.object(h, "find_templates_in_region", return_value={}), \
                mock.patch.object(h, "read_text_from_image", return_value="Unknown"):
            ok, _ = tp._save_productivity_workers()

        self.assertFalse(ok)
        self.assertEqual(tp.productivity_workers, [])


class TestSelectWorkersSafety(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(h.TradingPost, "_initialize"):
            self.tp = h.TradingPost(1, 1, 1)

    def test_unknown_worker_name_aborts_before_sorting(self):
        with mock.patch.object(self.tp, "_sort_workers") as sort:
            self.assertFalse(self.tp._select_workers(["Proviso", "NotAWorker"]))
        sort.assert_not_called()

    def test_duplicate_worker_name_aborts_before_sorting(self):
        with mock.patch.object(self.tp, "_sort_workers") as sort:
            self.assertFalse(self.tp._select_workers(["Proviso", "Proviso"]))
        sort.assert_not_called()


if __name__ == "__main__":
    unittest.main()
