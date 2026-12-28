import logging
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.handle_trading_posts as h


PRODUCTIVITY = ["Texas", "Lappland", "Exusiai"]
OTHER_PRODUCTIVITY = ["Gummy", "Tuye", "Jaye"]
CURSE = list(h.WorkerConfig.CURSE_WORKERS)


def _make_tp(tp_id=1, previous=None, productivity=None):
    tp = object.__new__(h.TradingPost)
    tp.id = tp_id
    tp.productivity_workers = list(productivity or [])
    tp.execution_time = 0.0
    tp.is_cursed = False
    tp._curse_workers_confirmed = False
    tp._curse_workers_saved = False
    tp._curse_prepared = False
    tp._previous_workers_by_tp = dict(previous or {})
    tp.logger = logging.getLogger("test-worker-recovery")
    return tp


class TestWorkerRecoveryGuard(unittest.TestCase):
    def test_no_previous_workers_skips_worker_panel(self):
        tp = _make_tp(previous={})

        with mock.patch.object(tp, "_enter_workers_section") as enter:
            result = tp._guard_curse_workers_after_rescan()

        self.assertEqual(result, "ok")
        enter.assert_not_called()

    def test_non_curse_workers_are_treated_as_productivity_and_panel_closed(self):
        tp = _make_tp(previous={1: PRODUCTIVITY})
        with mock.patch.object(
            tp, "_enter_workers_section", return_value=(True, 0)
        ), mock.patch.object(
            tp, "_identify_assigned_workers", return_value=OTHER_PRODUCTIVITY
        ), mock.patch.object(tp, "_cancel_worker_section") as cancel, \
                mock.patch.object(tp, "_deselect_all_workers") as deselect, \
                mock.patch.object(tp, "_select_workers") as select, \
                mock.patch.object(tp, "_confirm_workers") as confirm:
            result = tp._guard_curse_workers_after_rescan()

        self.assertEqual(result, "ok")
        cancel.assert_called_once()
        deselect.assert_not_called()
        select.assert_not_called()
        confirm.assert_not_called()
        self.assertEqual(tp.productivity_workers, OTHER_PRODUCTIVITY)

    def test_curse_workers_are_replaced_with_previous_productivity_workers(self):
        tp = _make_tp(previous={1: PRODUCTIVITY})
        with mock.patch.object(
            tp, "_enter_workers_section", return_value=(True, 0)
        ), mock.patch.object(
            tp, "_identify_assigned_workers", return_value=list(reversed(CURSE))
        ), mock.patch.object(
            tp, "_deselect_all_workers", return_value=True
        ) as deselect, mock.patch.object(
            tp, "_select_workers", return_value=True
        ) as select, mock.patch.object(
            tp, "_confirm_workers", return_value=True
        ) as confirm, mock.patch.object(
            tp, "_collect_orders"
        ) as collect, mock.patch.object(
            h, "_remember_productivity_workers"
        ) as remember, mock.patch.object(
            h.TradingPost, "_stationed_tp_id", None
        ):
            result = tp._guard_curse_workers_after_rescan()
            self.assertEqual(h.TradingPost._stationed_tp_id, 1)

        self.assertEqual(result, "restored")
        deselect.assert_called_once()
        select.assert_called_once_with(PRODUCTIVITY)
        confirm.assert_called_once()
        collect.assert_called_once_with(max_attempts=1)
        remember.assert_called_once_with(1, PRODUCTIVITY)
        self.assertEqual(tp.productivity_workers, PRODUCTIVITY)
        self.assertFalse(tp.is_cursed)

    def test_unreadable_workers_fail_guard_and_close_panel(self):
        tp = _make_tp(previous={1: PRODUCTIVITY})
        with mock.patch.object(
            tp, "_enter_workers_section", return_value=(True, 0)
        ), mock.patch.object(
            tp, "_identify_assigned_workers", return_value=[]
        ), mock.patch.object(tp, "_cancel_worker_section") as cancel:
            result = tp._guard_curse_workers_after_rescan()

        self.assertEqual(result, "failed")
        cancel.assert_called_once()
        self.assertEqual(tp.productivity_workers, [])

    def test_failed_restore_attempt_cancels_panel_and_reports_failure(self):
        tp = _make_tp(previous={1: PRODUCTIVITY})
        with mock.patch.object(
            tp, "_enter_workers_section", return_value=(True, 0)
        ), mock.patch.object(
            tp, "_identify_assigned_workers", return_value=CURSE
        ), mock.patch.object(
            tp, "_deselect_all_workers", return_value=True
        ), mock.patch.object(
            tp, "_select_workers", return_value=False
        ) as select, mock.patch.object(
            tp, "_confirm_workers"
        ) as confirm, mock.patch.object(
            tp, "_cancel_worker_section"
        ) as cancel, mock.patch.object(
            h, "_remember_productivity_workers"
        ) as remember:
            result = tp._guard_curse_workers_after_rescan()

        self.assertEqual(result, "failed")
        select.assert_called_once_with(PRODUCTIVITY)
        confirm.assert_not_called()
        cancel.assert_called_once()
        remember.assert_not_called()
        self.assertEqual(tp.productivity_workers, [])


class TestInitializeWorkerGuard(unittest.TestCase):
    def test_restore_reads_timer_again_before_scheduling_curse(self):
        tp = _make_tp(previous={1: PRODUCTIVITY})
        with mock.patch.object(
            tp, "_update_execution_time", side_effect=[True, True]
        ) as update, mock.patch.object(
            tp, "_guard_curse_workers_after_rescan", return_value="restored"
        ) as guard, mock.patch.object(tp, "_schedule_curse") as schedule, \
                mock.patch.object(tp, "_schedule_retry") as retry, \
                mock.patch.object(h, "static_wait") as wait:
            tp._initialize()

        self.assertEqual(update.call_count, 2)
        guard.assert_called_once()
        schedule.assert_called_once()
        retry.assert_not_called()
        wait.assert_not_called()

    def test_guard_failure_clears_timer_and_schedules_retry(self):
        tp = _make_tp(previous={1: PRODUCTIVITY})
        tp.execution_time = 123.0
        with mock.patch.object(
            tp, "_update_execution_time", return_value=True
        ), mock.patch.object(
            tp, "_guard_curse_workers_after_rescan", return_value="failed"
        ) as guard, mock.patch.object(tp, "_schedule_curse") as schedule, \
                mock.patch.object(tp, "_schedule_retry") as retry, \
                mock.patch.object(h, "static_wait") as wait:
            tp._initialize()

        self.assertEqual(guard.call_count, 3)
        schedule.assert_not_called()
        retry.assert_called_once_with(True, delay=15)
        self.assertEqual(tp.execution_time, 0.0)
        self.assertEqual(wait.call_count, 2)


class TestPersistedWorkerState(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.path = Path(self.tmpdir.name) / "saved_productivity_workers.json"
        patcher = mock.patch.object(
            h, "_saved_worker_state_path", return_value=self.path
        )
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_remember_and_load_round_trip(self):
        h._remember_productivity_workers(2, PRODUCTIVITY)
        self.assertEqual(h._load_saved_productivity_workers(), {2: PRODUCTIVITY})

    def test_curse_workers_are_not_saved_as_productivity_workers(self):
        h._remember_productivity_workers(1, PRODUCTIVITY)
        h._remember_productivity_workers(1, CURSE)
        self.assertEqual(h._load_saved_productivity_workers(), {1: PRODUCTIVITY})

    def test_invalid_or_corrupt_state_is_ignored(self):
        self.path.write_text("{not json", encoding="utf-8")
        with mock.patch.object(h.logger, "warning") as warning:
            self.assertEqual(h._load_saved_productivity_workers(), {})
        warning.assert_called_once()

        self.path.write_text(
            '{"1": ["Proviso", "Quartz", "Tequila"], "bad": ["Texas"]}',
            encoding="utf-8",
        )
        self.assertEqual(h._load_saved_productivity_workers(), {})

    def test_snapshot_merges_disk_and_current_instances(self):
        old_instance = SimpleNamespace(id=1, productivity_workers=PRODUCTIVITY)
        saved_instances = list(h.TradingPost._instances)
        try:
            h.TradingPost._instances[:] = [old_instance]
            with mock.patch.object(
                h,
                "_load_saved_productivity_workers",
                return_value={2: OTHER_PRODUCTIVITY},
            ):
                snapshot = h._known_productivity_workers_snapshot()
        finally:
            h.TradingPost._instances[:] = saved_instances
        self.assertEqual(
            snapshot,
            {1: PRODUCTIVITY, 2: OTHER_PRODUCTIVITY},
        )


class TestHandlePassesWorkerSnapshot(unittest.TestCase):
    def test_handle_passes_snapshot_to_scanner(self):
        with mock.patch.object(h, "TradingPost") as tp_cls, \
                mock.patch.object(
                    h,
                    "_known_productivity_workers_snapshot",
                    return_value={1: PRODUCTIVITY},
                ), mock.patch.object(
                    h, "_scan_and_initialize_trading_posts"
                ) as scan:
            tp_cls._last_factory_collection_time = 0.0
            tp_cls.initiate_cursing_protocol.return_value = False
            h.handle_trading_posts()

        scan.assert_called_once_with({1: PRODUCTIVITY})


if __name__ == "__main__":
    unittest.main()
