import datetime
import unittest
from unittest import mock

from utils.time_helper import get_ist_time_and_remaining, _IST_TIMEZONE


class TestTimeHelper(unittest.TestCase):
    def _ts(self, hour, minute, second):
        return datetime.datetime(
            2026, 12, 27, hour, minute, second, tzinfo=_IST_TIMEZONE
        ).timestamp()

    def test_formatted_time_includes_seconds(self):
        cases = [
            (9, 41, 34, "9:41:34 AM"),
            (12, 5, 9, "12:05:09 PM"),
            (0, 3, 4, "12:03:04 AM"),
        ]
        for hour, minute, second, expected in cases:
            with self.subTest(expected=expected):
                formatted, _ = get_ist_time_and_remaining(self._ts(hour, minute, second))
                self.assertEqual(formatted, expected)

    def test_remaining_time_future_and_overdue(self):
        target = self._ts(10, 0, 0)
        with mock.patch("utils.time_helper.time.time", return_value=target - 3725):
            _, remaining = get_ist_time_and_remaining(target)
            self.assertEqual(remaining, "01h 02m 05s")

        with mock.patch("utils.time_helper.time.time", return_value=target + 65):
            _, remaining = get_ist_time_and_remaining(target)
            self.assertEqual(remaining, "OVERDUE by 00h 01m 05s")


if __name__ == "__main__":
    unittest.main()
