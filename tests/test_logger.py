import os
import unittest

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

from utils.logger import _ist_log_converter


class TestLogTimezone(unittest.TestCase):
    def test_log_timestamps_use_ist(self):
        # 1970-01-01 00:00:00 UTC == 1970-01-01 05:30:00 IST
        tm = _ist_log_converter(0)
        self.assertEqual((tm.tm_hour, tm.tm_min, tm.tm_sec), (5, 30, 0))


if __name__ == "__main__":
    unittest.main()
