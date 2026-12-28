import os
import unittest

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

from tasks.handle_trading_posts import TradingPost


class TestStateReset(unittest.TestCase):
    def test_reset_state_clears_instances_queue_and_timestamps(self):
        cls = TradingPost
        saved = (
            list(cls._instances),
            list(cls._curse_uncurse_queue),
            cls._seq_counter,
            cls._stationed_tp_id,
            cls._last_validation_time,
            cls._last_action_time,
            cls._last_factory_collection_time,
        )
        try:
            cls._instances.append(object())
            cls._curse_uncurse_queue.append((1.0, 1, object(), True))
            cls._seq_counter = 7
            cls._stationed_tp_id = 2
            cls._last_validation_time = 123.0
            cls._last_action_time = 456.0
            cls._last_factory_collection_time = 789.0

            cls.reset_state()

            self.assertEqual(cls._instances, [])
            self.assertEqual(cls._curse_uncurse_queue, [])
            self.assertEqual(cls._seq_counter, 0)
            self.assertIsNone(cls._stationed_tp_id)
            self.assertEqual(cls._last_validation_time, 0.0)
            self.assertEqual(cls._last_action_time, 0.0)
            self.assertEqual(cls._last_factory_collection_time, 0.0)
        finally:
            cls._instances[:] = saved[0]
            cls._curse_uncurse_queue[:] = saved[1]
            cls._seq_counter = saved[2]
            cls._stationed_tp_id = saved[3]
            cls._last_validation_time = saved[4]
            cls._last_action_time = saved[5]
            cls._last_factory_collection_time = saved[6]


if __name__ == "__main__":
    unittest.main()
