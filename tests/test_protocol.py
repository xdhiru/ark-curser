import os
import unittest
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.handle_trading_posts as h
from tasks.factory_collection import CollectionResult


class _StopTest(BaseException):
    pass


class _GuardError(BaseException):
    pass


class FakeTime:
    def __init__(self, now=0.0):
        self.now = now
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        if len(self.sleeps) > 50:
            raise _GuardError("Protocol loop did not stop")
        self.now += seconds


class FakeTP:
    def __init__(
        self,
        tp_id,
        calls,
        stop_on_curse=False,
        stop_on_uncurse=False,
        stop_on_retry=False,
        curse_result=(True, 0),
        uncurse_result=(True, 0),
        raise_on_curse=False,
        prepare_result=True,
    ):
        self.id = tp_id
        self.calls = calls
        self.stop_on_curse = stop_on_curse
        self.stop_on_uncurse = stop_on_uncurse
        self.stop_on_retry = stop_on_retry
        self.curse_result = curse_result
        self.uncurse_result = uncurse_result
        self.raise_on_curse = raise_on_curse
        self.prepare_result = prepare_result

    def prepare_curse(self):
        self.calls.append(("prepare", self.id))
        return self.prepare_result

    def curse(self, use_drones=False):
        self.calls.append(("curse", self.id, use_drones))
        if self.raise_on_curse:
            raise RuntimeError("simulated curse failure")
        if self.stop_on_curse:
            raise _StopTest()
        return self.curse_result

    def uncurse(self):
        self.calls.append(("uncurse", self.id))
        if self.stop_on_uncurse:
            raise _StopTest()
        return self.uncurse_result

    def _schedule_retry(self, is_curse, delay=15.0):
        self.calls.append(("retry", self.id, is_curse, delay))
        if self.stop_on_retry:
            raise _StopTest()

    def _is_inside_this_tp(self):
        return True

    def ensure_inside(self):
        return True


class TestCursingProtocol(unittest.TestCase):
    def setUp(self):
        self.TP = h.TradingPost
        self._saved = (
            self.TP._curse_uncurse_queue,
            self.TP._last_validation_time,
            self.TP._last_action_time,
            self.TP._last_factory_collection_time,
            self.TP._stationed_tp_id,
            self.TP._seq_counter,
        )
        self.TP._curse_uncurse_queue = []
        self.TP._last_validation_time = 0.0
        self.TP._last_action_time = 0.0
        self.TP._last_factory_collection_time = 0.0
        self.TP._stationed_tp_id = None
        self.TP._seq_counter = 0

    def tearDown(self):
        (
            self.TP._curse_uncurse_queue,
            self.TP._last_validation_time,
            self.TP._last_action_time,
            self.TP._last_factory_collection_time,
            self.TP._stationed_tp_id,
            self.TP._seq_counter,
        ) = self._saved

    def _run(self, clock, events, validate_results=None, last_validation=0.0, last_action=0.0):
        """Run protocol with fakes until the configured fake TP raises _StopTest."""
        ft = FakeTime(clock)
        calls = events[0][2].calls
        validate_calls = []
        results = list(validate_results or [])

        def fake_validate():
            validate_calls.append(ft.now)
            return results.pop(0) if results else True

        self.TP._curse_uncurse_queue = list(events)
        self.TP._curse_uncurse_queue.sort(key=lambda e: e[0])
        self.TP._last_validation_time = last_validation
        self.TP._last_action_time = last_action

        with mock.patch.object(h, "time", ft), \
                mock.patch.object(h, "validate_login_session", side_effect=fake_validate), \
                mock.patch.object(h, "is_login_expired", return_value=False), \
                mock.patch.object(h, "perform_login", return_value=True), \
                mock.patch.object(h, "STAY_INSIDE_TP", True):
            with self.assertRaises(_StopTest):
                self.TP.initiate_cursing_protocol()
        return ft, calls, validate_calls

    def test_sleep_then_validate_then_curse_and_skip_close_group(self):
        calls = []
        tp1 = FakeTP(1, calls)
        tp2 = FakeTP(2, calls, stop_on_curse=True)
        ft, calls, validate_calls = self._run(
            0.0,
            [(1000.0, 1, tp1, True), (1100.0, 2, tp2, True)],
        )
        self.assertEqual(validate_calls, [940.0])
        self.assertEqual(
            calls,
            [
                ("prepare", 1), ("curse", 1, True),
                ("prepare", 2), ("curse", 2, False),
            ],
        )
        # Wake at 940 -> prep at 975 -> swap at 1000, then repeat for TP 2.
        self.assertEqual(ft.sleeps, [940.0, 35.0, 25.0, 40.0, 35.0, 25.0])
        self.assertEqual(self.TP._last_action_time, 1000.0)

    def test_idle_gap_validates_after_wake_before_curse(self):
        calls = []
        tp1 = FakeTP(1, calls, stop_on_curse=True)
        ft, calls, validate_calls = self._run(
            0.0,
            [(1000.0, 1, tp1, True)],
            last_validation=100.0,
            last_action=100.0,
        )
        self.assertEqual(validate_calls, [940.0])
        self.assertEqual(calls, [("prepare", 1), ("curse", 1, False)])
        self.assertEqual(ft.sleeps, [940.0, 35.0, 25.0])

    def test_uncurse_never_triggers_idle_validation(self):
        calls = []
        tp1 = FakeTP(1, calls, stop_on_uncurse=True)
        tp1.is_cursed = True
        ft, calls, validate_calls = self._run(
            0.0,
            [(1000.0, 1, tp1, False)],
        )
        self.assertEqual(validate_calls, [])
        self.assertEqual(calls, [("uncurse", 1)])
        self.assertEqual(ft.sleeps, [940.0, 60.0])

    def test_failed_validation_retries_without_curse(self):
        calls = []
        tp1 = FakeTP(1, calls, stop_on_retry=True)
        ft, calls, validate_calls = self._run(
            0.0,
            [(1000.0, 1, tp1, True)],
            validate_results=[False],
        )
        self.assertEqual(validate_calls, [940.0])
        self.assertEqual(calls, [("retry", 1, True, 15)])
        self.assertEqual(self.TP._last_validation_time, 0.0)

    def test_failed_curse_does_not_count_as_recent_action(self):
        calls = []
        tp1 = FakeTP(1, calls, curse_result=(False, 0), stop_on_retry=True)
        ft, calls, validate_calls = self._run(
            0.0,
            [(1000.0, 1, tp1, True)],
        )
        self.assertEqual(calls, [("prepare", 1), ("curse", 1, False), ("retry", 1, True, 15)])
        self.assertEqual(self.TP._last_action_time, 0.0)

    def test_failed_prepare_retries_without_curse(self):
        calls = []
        tp1 = FakeTP(1, calls, stop_on_retry=True, prepare_result=False)
        ft, calls, validate_calls = self._run(
            0.0,
            [(1000.0, 1, tp1, True)],
        )
        self.assertEqual(validate_calls, [940.0])
        self.assertEqual(calls, [("prepare", 1), ("retry", 1, True, 15)])
        self.assertEqual(ft.sleeps, [940.0, 35.0])

    def test_failed_recovery_validation_not_stamped_as_valid(self):
        calls = []
        tp1 = FakeTP(1, calls, raise_on_curse=True)
        ft = FakeTime(1000.0)
        self.TP._curse_uncurse_queue = [(1000.0, 1, tp1, True)]
        self.TP._last_validation_time = 100.0
        self.TP._last_action_time = 100.0
        with mock.patch.object(h, "time", ft), \
                mock.patch.object(h, "validate_login_session", return_value=False) as validate, \
                mock.patch.object(h, "is_workers_section_open", return_value=False):
            with self.assertRaises(_GuardError):
                self.TP.initiate_cursing_protocol()
        validate.assert_called_once()
        # Protocol start resets validation; failed recovery must leave it stale.
        self.assertEqual(self.TP._last_validation_time, 0.0)

    def test_failed_curse_rescheduled_even_if_uncurse_queued_for_same_tp(self):
        calls = []
        tp1 = FakeTP(1, calls, raise_on_curse=True, stop_on_uncurse=True)
        tp1._curse_prepared = True
        ft, calls, validate_calls = self._run(
            1000.0,
            [(1000.0, 1, tp1, True), (1100.0, 2, tp1, False)],
            validate_results=[True],
        )
        self.assertIn(("retry", 1, True, 20), calls)
        self.assertIn(("uncurse", 1), calls)
        self.assertFalse(tp1._curse_prepared)

    def test_uncurse_pre_entry_uses_ensure_inside_without_forced_base_trip(self):
        calls = []

        class OutsideTP(FakeTP):
            def _is_inside_this_tp(self):
                return False

            def ensure_inside(self):
                self.calls.append(("ensure_inside", self.id))
                return True

        tp1 = OutsideTP(1, calls, stop_on_uncurse=True)
        with mock.patch.object(h, "reach_base_left_side", return_value=True) as base:
            ft, calls, validate_calls = self._run(
                0.0,
                [(1000.0, 1, tp1, False)],
            )
        base.assert_not_called()
        self.assertIn(("ensure_inside", 1), calls)
        self.assertIn(("uncurse", 1), calls)

    def test_factory_collection_runs_after_uncurse_for_long_idle_curse(self):
        calls = []
        tp1 = FakeTP(1, calls)
        tp2 = FakeTP(2, calls, stop_on_curse=True)
        collected = []

        def fake_collect():
            collected.append(self.TP._last_action_time)
            return True

        with mock.patch.object(h, "collect_factory_products", side_effect=fake_collect):
            ft, calls, validate_calls = self._run(
                0.0,
                [(200.0, 1, tp1, False), (700.0, 2, tp2, True)],
            )

        self.assertEqual(collected, [200.0])
        self.assertEqual(validate_calls, [640.0])
        self.assertEqual(self.TP._last_action_time, 200.0)
        self.assertEqual(ft.sleeps, [140.0, 60.0, 440.0, 35.0, 25.0])

    def test_factory_collection_skipped_for_short_idle_gap(self):
        calls = []
        tp1 = FakeTP(1, calls)
        tp2 = FakeTP(2, calls, stop_on_curse=True)
        with mock.patch.object(h, "collect_factory_products") as collect:
            self._run(0.0, [(200.0, 1, tp1, False), (480.0, 2, tp2, True)])
        collect.assert_not_called()

    def test_factory_collection_skipped_when_next_event_is_uncurse(self):
        calls = []
        tp1 = FakeTP(1, calls)
        tp2 = FakeTP(2, calls, stop_on_uncurse=True)
        with mock.patch.object(h, "collect_factory_products") as collect:
            self._run(0.0, [(200.0, 1, tp1, False), (800.0, 2, tp2, False)])
        collect.assert_not_called()

    def test_factory_collection_not_run_after_curse(self):
        calls = []
        tp1 = FakeTP(1, calls)
        tp2 = FakeTP(2, calls, stop_on_curse=True)
        with mock.patch.object(h, "collect_factory_products") as collect:
            self._run(0.0, [(200.0, 1, tp1, True), (800.0, 2, tp2, True)])
        collect.assert_not_called()

    def test_factory_collection_not_run_after_failed_uncurse(self):
        calls = []
        tp1 = FakeTP(1, calls, uncurse_result=(False, 0), stop_on_retry=True)
        tp2 = FakeTP(2, calls, stop_on_curse=True)
        with mock.patch.object(h, "collect_factory_products") as collect:
            self._run(0.0, [(200.0, 1, tp1, False), (800.0, 2, tp2, True)])
        collect.assert_not_called()

    def test_factory_collection_respects_cooldown(self):
        calls = []
        tp1 = FakeTP(1, calls)
        tp2 = FakeTP(2, calls, stop_on_curse=True)
        self.TP._last_factory_collection_time = 150.0
        with mock.patch.object(h, "collect_factory_products") as collect:
            self._run(0.0, [(200.0, 1, tp1, False), (700.0, 2, tp2, True)])
        collect.assert_not_called()

    def test_factory_collection_disabled_by_config(self):
        calls = []
        tp1 = FakeTP(1, calls)
        tp2 = FakeTP(2, calls, stop_on_curse=True)
        with mock.patch.object(h, "FACTORY_COLLECTION_ENABLED", False), \
                mock.patch.object(h, "collect_factory_products") as collect:
            self._run(0.0, [(200.0, 1, tp1, False), (700.0, 2, tp2, True)])
        collect.assert_not_called()

    def test_factory_collection_exception_does_not_break_protocol(self):
        calls = []
        tp1 = FakeTP(1, calls)
        tp2 = FakeTP(2, calls, stop_on_curse=True)
        with mock.patch.object(
            h, "collect_factory_products", side_effect=RuntimeError("boom")
        ) as collect:
            ft, calls, validate_calls = self._run(
                0.0,
                [(200.0, 1, tp1, False), (700.0, 2, tp2, True)],
            )
        collect.assert_called_once()
        self.assertEqual(validate_calls, [640.0])
        self.assertIn(("curse", 2, False), calls)

    def test_protocol_returns_restart_request_when_tp_order_collected(self):
        calls = []
        tp1 = FakeTP(1, calls)
        tp2 = FakeTP(2, calls, stop_on_curse=True)
        ft = FakeTime(0.0)
        self.TP._curse_uncurse_queue = [
            (200.0, 1, tp1, False),
            (700.0, 2, tp2, True),
        ]
        result = CollectionResult(
            True, factory_collected=True, tp_orders_collected=True
        )
        with mock.patch.object(h, "time", ft), \
                mock.patch.object(h, "validate_login_session") as validate, \
                mock.patch.object(h, "is_login_expired", return_value=False), \
                mock.patch.object(h, "STAY_INSIDE_TP", True), \
                mock.patch.object(
                    h, "collect_factory_products", return_value=result
                ) as collect:
            restart = self.TP.initiate_cursing_protocol()

        self.assertTrue(restart)
        collect.assert_called_once()
        validate.assert_not_called()
        self.assertEqual(calls, [("uncurse", 1)])
        self.assertEqual(ft.sleeps, [140.0, 60.0])


class TestHandleTradingPostsRestart(unittest.TestCase):
    def test_handle_rescans_all_tps_and_preserves_collection_cooldown(self):
        class _StopRescan(BaseException):
            pass

        created = []
        resets = []
        protocol_calls = []

        class FakeTPClass:
            _last_factory_collection_time = 0.0

            @classmethod
            def reset_state(cls):
                resets.append(cls._last_factory_collection_time)
                cls._last_factory_collection_time = 0.0

            def __init__(self, x, y, tp_id):
                self.id = tp_id if tp_id is not None else 1
                created.append(
                    (x, y, self.id, FakeTPClass._last_factory_collection_time)
                )

            @classmethod
            def initiate_cursing_protocol(cls):
                protocol_calls.append(cls._last_factory_collection_time)
                if len(protocol_calls) == 1:
                    cls._last_factory_collection_time = 1234.0
                    return True
                raise _StopRescan()

        matches = [{"x": 220, "y": 590}]
        with mock.patch.object(h, "TradingPost", FakeTPClass), \
                mock.patch.object(
                    h, "reach_base_left_side", return_value=True
                ) as reach_left, \
                mock.patch.object(
                    h, "find_trading_posts", return_value=matches
                ) as find:
            with self.assertRaises(_StopRescan):
                h.handle_trading_posts()

        self.assertEqual(resets, [0.0, 1234.0])
        self.assertEqual(
            created,
            [
                (220, 590, 1, 0.0),
                (220, 590, 1, 1234.0),
            ],
        )
        self.assertEqual(protocol_calls, [0.0, 1234.0])
        self.assertEqual(reach_left.call_count, 2)
        self.assertEqual(find.call_count, 2)

    def test_handle_retries_failed_restart_rescan_after_session_check(self):
        class _StopRescan(BaseException):
            pass

        created = []
        protocol_calls = []

        class FakeTPClass:
            _last_factory_collection_time = 0.0

            @classmethod
            def reset_state(cls):
                cls._last_factory_collection_time = 0.0

            def __init__(self, x, y, tp_id):
                self.id = tp_id if tp_id is not None else 1
                created.append(
                    (x, y, self.id, FakeTPClass._last_factory_collection_time)
                )

            @classmethod
            def initiate_cursing_protocol(cls):
                protocol_calls.append(cls._last_factory_collection_time)
                if len(protocol_calls) == 1:
                    cls._last_factory_collection_time = 1234.0
                    return True
                raise _StopRescan()

        ft = FakeTime(0.0)
        matches = [{"x": 220, "y": 590}]
        with mock.patch.object(h, "TradingPost", FakeTPClass), \
                mock.patch.object(h, "time", ft), \
                mock.patch.object(
                    h,
                    "reach_base_left_side",
                    side_effect=[True, False, True],
                ) as reach_left, \
                mock.patch.object(
                    h, "find_trading_posts", return_value=matches
                ) as find, \
                mock.patch.object(
                    h, "validate_login_session", return_value=True
                ) as validate:
            with self.assertRaises(_StopRescan):
                h.handle_trading_posts()

        self.assertEqual(reach_left.call_count, 3)
        self.assertEqual(find.call_count, 2)
        validate.assert_called_once()
        self.assertEqual(ft.sleeps, [5.0])
        self.assertEqual(
            created,
            [
                (220, 590, 1, 0.0),
                (220, 590, 1, 1234.0),
            ],
        )
        self.assertEqual(protocol_calls, [0.0, 1234.0])


if __name__ == "__main__":
    unittest.main()
