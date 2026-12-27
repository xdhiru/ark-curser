import os
import unittest
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.handle_trading_posts as h


class FakeTP:
    def __init__(self, tp_id, execution_time=0.0, is_cursed=False):
        self.id = tp_id
        self.execution_time = execution_time
        self.is_cursed = is_cursed


class TestConflictDetection(unittest.TestCase):
    def setUp(self):
        self.TP = h.TradingPost
        self._saved_queue = self.TP._curse_uncurse_queue
        self._saved_instances = self.TP._instances
        self.TP._curse_uncurse_queue = []
        self.TP._instances = []

    def tearDown(self):
        self.TP._curse_uncurse_queue = self._saved_queue
        self.TP._instances = self._saved_instances

    def test_future_other_curse_within_horizon_is_conflict(self):
        tp = FakeTP(1, execution_time=1000.0)
        other = FakeTP(2)
        self.TP._instances = [tp, other]
        self.TP._curse_uncurse_queue = [(1060.0, 1, other, True)]
        self.assertTrue(self.TP._has_conflict(tp, 960.0))

    def test_other_uncurse_event_alone_is_not_conflict(self):
        tp = FakeTP(1, execution_time=1000.0)
        other = FakeTP(2)
        self.TP._instances = [tp, other]
        self.TP._curse_uncurse_queue = [(1010.0, 1, other, False)]
        self.assertFalse(self.TP._has_conflict(tp, 960.0))

    def test_active_cursed_tp_with_close_completion_is_conflict(self):
        tp = FakeTP(1, execution_time=1000.0)
        other = FakeTP(2, execution_time=1100.0, is_cursed=True)
        self.TP._instances = [tp, other]
        self.assertTrue(self.TP._has_conflict(tp, 960.0))

    def test_active_cursed_tp_far_completion_not_conflict(self):
        tp = FakeTP(1, execution_time=1000.0)
        other = FakeTP(2, execution_time=2000.0, is_cursed=True)
        self.TP._instances = [tp, other]
        self.assertFalse(self.TP._has_conflict(tp, 960.0))

    def test_other_tp_far_future_curse_not_conflict(self):
        tp = FakeTP(1, execution_time=1000.0)
        other = FakeTP(2)
        self.TP._instances = [tp, other]
        self.TP._curse_uncurse_queue = [(1500.0, 1, other, True)]
        self.assertFalse(self.TP._has_conflict(tp, 960.0))


if __name__ == "__main__":
    unittest.main()
