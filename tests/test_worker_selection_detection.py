import os
import unittest

import numpy as np

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.handle_trading_posts as h


class TestWorkerSelectionDetection(unittest.TestCase):
    @staticmethod
    def _frame_with_border(x1, x2, y, width=1920, height=1080):
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        # BGR cyan selection border
        frame[y, x1:x2] = (255, 255, 0)
        return frame

    def test_detects_cyan_selection_border_for_match(self):
        frame = self._frame_with_border(630, 800, 531)
        self.assertTrue(h.is_worker_card_selected(frame, {"x": 712, "y": 505}))
        self.assertTrue(h.any_worker_card_selected(frame))

    def test_other_row_and_adjacent_card_are_distinguished(self):
        frame = self._frame_with_border(630, 800, 952)
        # row 2 card match
        self.assertTrue(h.is_worker_card_selected(frame, {"x": 712, "y": 929}))
        # far right card in row 1 should not be considered selected
        self.assertFalse(h.is_worker_card_selected(frame, {"x": 1500, "y": 505}))

    def test_no_border_or_short_cyan_run_is_not_selected(self):
        empty = np.zeros((1080, 1920, 3), dtype=np.uint8)
        self.assertFalse(h.is_worker_card_selected(empty, {"x": 712, "y": 505}))
        self.assertFalse(h.any_worker_card_selected(empty))

        short = self._frame_with_border(630, 660, 531)  # only 30px
        self.assertFalse(h.is_worker_card_selected(short, {"x": 712, "y": 505}))
        self.assertFalse(h.any_worker_card_selected(short))

        # Gray unselected border should not trigger cyan detection
        gray = np.zeros((1080, 1920, 3), dtype=np.uint8)
        gray[531, 630:800] = (200, 200, 200)
        self.assertFalse(h.any_worker_card_selected(gray))

    def test_none_frame_safe(self):
        self.assertFalse(h.is_worker_card_selected(None, {"x": 1, "y": 505}))
        self.assertFalse(h.any_worker_card_selected(None))


if __name__ == "__main__":
    unittest.main()
