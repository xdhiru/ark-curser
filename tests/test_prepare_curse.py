import logging
import os
import unittest
from contextlib import contextmanager
from unittest import mock

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

import tasks.handle_trading_posts as h
from utils.config_loader import get_config_value


@contextmanager
def _inside(value):
    yield value


class TestPrepareCurse(unittest.TestCase):
    def setUp(self):
        self.tp = h.TradingPost.__new__(h.TradingPost)
        self.tp.logger = logging.getLogger("test-prepare-curse")
        self.tp._curse_prepared = False

    def test_prepare_opens_worker_panel_and_marks_prepared(self):
        with mock.patch.object(self.tp, "_ensure_inside_tp", return_value=_inside(True)), \
                mock.patch.object(
                    self.tp, "_prepare_worker_panel_for_curse", return_value=True
                ), \
                mock.patch.object(self.tp, "_cancel_worker_section") as cancel:
            self.assertTrue(self.tp.prepare_curse())

        self.assertTrue(self.tp._curse_prepared)
        cancel.assert_not_called()

    def test_prepare_failure_closes_panel_and_clears_flag(self):
        with mock.patch.object(self.tp, "_ensure_inside_tp", return_value=_inside(True)), \
                mock.patch.object(
                    self.tp, "_prepare_worker_panel_for_curse", return_value=False
                ), \
                mock.patch.object(self.tp, "_cancel_worker_section") as cancel:
            self.assertFalse(self.tp.prepare_curse())

        self.assertFalse(self.tp._curse_prepared)
        cancel.assert_called_once()

    def test_prepare_already_prepared_short_circuits(self):
        self.tp._curse_prepared = True
        with mock.patch.object(self.tp, "_ensure_inside_tp") as ensure:
            self.assertTrue(self.tp.prepare_curse())
        ensure.assert_not_called()

    def test_prep_lead_config(self):
        prelay = float(get_config_value("curse_prelay", 20))
        lead = float(get_config_value("curse_prep_lead", 25))
        buffer = float(get_config_value("curse_execution_buffer", 60))
        self.assertGreater(prelay, 0)
        self.assertGreater(lead, 0)
        self.assertLessEqual(lead, buffer)


if __name__ == "__main__":
    unittest.main()
