import os
import unittest
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.handle_trading_posts as h


class TestScheduleRetry(unittest.TestCase):
    def setUp(self):
        h.TradingPost.reset_state()

    def tearDown(self):
        h.TradingPost.reset_state()

    def _make_tp(self, execution_time):
        tp = object.__new__(h.TradingPost)
        tp.id = 1
        tp.execution_time = execution_time
        tp.logger = mock.Mock()
        return tp

    def test_precompletion_uncurse_retry_does_not_run_early_or_immediately(self):
        tp = self._make_tp(execution_time=1000.0)
        now = 950.0
        with mock.patch.object(h.time, "time", return_value=now):
            tp._schedule_retry(False, delay=15.0)

        event_time = h.TradingPost._curse_uncurse_queue[0][0]
        intended = 1000.0 + h.UNCURSE_DELAY
        # Wake time (event_time - buffer) must respect the retry delay...
        self.assertGreaterEqual(event_time - h.CURSE_EXECUTION_BUFFER, now + 15.0)
        # ...and the action must never precede intended order completion time.
        self.assertGreaterEqual(event_time, intended)

    def test_precompletion_uncurse_retry_keeps_far_future_target_time(self):
        tp = self._make_tp(execution_time=1200.0)
        now = 950.0
        with mock.patch.object(h.time, "time", return_value=now):
            tp._schedule_retry(False, delay=15.0)

        event_time = h.TradingPost._curse_uncurse_queue[0][0]
        self.assertEqual(event_time, 1200.0 + h.UNCURSE_DELAY)

    def test_postcompletion_uncurse_retry_uses_delay_after_now(self):
        tp = self._make_tp(execution_time=900.0)
        now = 1000.0
        with mock.patch.object(h.time, "time", return_value=now):
            tp._schedule_retry(False, delay=15.0)

        event_time = h.TradingPost._curse_uncurse_queue[0][0]
        self.assertEqual(event_time, now + 15.0)

    def test_curse_retry_preserves_buffer_plus_delay(self):
        tp = self._make_tp(execution_time=1000.0)
        now = 900.0
        with mock.patch.object(h.time, "time", return_value=now):
            tp._schedule_retry(True, delay=15.0)

        event_time = h.TradingPost._curse_uncurse_queue[0][0]
        self.assertEqual(event_time, now + h.CURSE_EXECUTION_BUFFER + 15.0)


if __name__ == "__main__":
    unittest.main()
