import os
import unittest
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import utils.click_helper as click_helper


class _FakeTime:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class TestAdaptiveWaitRetryAction(unittest.TestCase):
    def test_retry_action_repeats_while_validator_stays_false(self):
        fake_time = _FakeTime()
        state = {"closed": False}
        retry_times = []

        def retry_action():
            retry_times.append(fake_time.now)
            state["closed"] = True
            return True

        with mock.patch.object(click_helper, "time", fake_time), \
                mock.patch.object(click_helper, "clear_screenshot_cache"), \
                mock.patch.object(click_helper.wait_optimizer, "record_wait_result") as record:
            result = click_helper.adaptive_wait(
                "confirm_test",
                lambda: state["closed"],
                timeout=5.0,
                poll_frequency=0.25,
                retry_action=retry_action,
                retry_interval=1.0,
            )

        self.assertTrue(result)
        self.assertEqual(retry_times, [1.0])
        record.assert_not_called()

    def test_precalculated_template_tap_does_not_record_fake_wait(self):
        with mock.patch.object(click_helper, "adb_tap", return_value=True), \
                mock.patch.object(click_helper.wait_optimizer, "record_wait_result") as record:
            ok, retries = click_helper.click_template(
                [{"x": 10, "y": 20}], wait_after=False
            )
        self.assertTrue(ok)
        self.assertEqual(retries, 0)
        record.assert_not_called()

    def test_retry_action_not_called_without_retry_interval(self):
        fake_time = _FakeTime()
        state = {"closed": False}

        with mock.patch.object(click_helper, "time", fake_time), \
                mock.patch.object(click_helper, "clear_screenshot_cache"), \
                mock.patch.object(click_helper.wait_optimizer, "record_wait_result"):
            result = click_helper.adaptive_wait(
                "confirm_test",
                lambda: state["closed"],
                timeout=0.5,
                poll_frequency=0.25,
                retry_action=lambda: state.update(closed=True),
                retry_interval=0.0,
            )

        self.assertFalse(result)
        self.assertFalse(state["closed"])


if __name__ == "__main__":
    unittest.main()
