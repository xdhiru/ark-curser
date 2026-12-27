import os
import unittest
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.handle_trading_posts as h


class TestInitializationRetry(unittest.TestCase):
    def setUp(self):
        h.TradingPost.reset_state()

    def tearDown(self):
        h.TradingPost.reset_state()

    def _make_tp(self):
        tp = object.__new__(h.TradingPost)
        tp.id = 1
        tp.execution_time = 0.0
        tp.logger = mock.Mock()
        return tp

    def test_initialize_retries_transient_timer_read_failure(self):
        tp = self._make_tp()
        with mock.patch.object(tp, "_update_execution_time", side_effect=[False, True]), \
                mock.patch.object(tp, "_schedule_curse") as schedule_curse, \
                mock.patch.object(h, "static_wait") as wait:
            tp._initialize()
        schedule_curse.assert_called_once()
        wait.assert_called_once_with("retry_delay")

    def test_initialize_schedules_retry_when_timer_stays_unreadable(self):
        tp = self._make_tp()
        with mock.patch.object(tp, "_update_execution_time", return_value=False), \
                mock.patch.object(tp, "_schedule_curse") as schedule_curse, \
                mock.patch.object(tp, "_schedule_retry") as schedule_retry, \
                mock.patch.object(h, "static_wait") as wait:
            tp._initialize()
        schedule_curse.assert_not_called()
        schedule_retry.assert_called_once_with(True, delay=15)
        self.assertEqual(wait.call_count, 2)


if __name__ == "__main__":
    unittest.main()
