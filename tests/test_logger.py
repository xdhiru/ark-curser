import os
import unittest

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

from utils.logger import _ist_log_converter, rotate_logs_on_startup


class TestLogTimezone(unittest.TestCase):
    def test_log_timestamps_use_ist(self):
        # 1970-01-01 00:00:00 UTC == 1970-01-01 05:30:00 IST
        tm = _ist_log_converter(0)
        self.assertEqual((tm.tm_hour, tm.tm_min, tm.tm_sec), (5, 30, 0))

    def test_zero_backup_count_removes_old_logs_without_creating_backup(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / "ark_curser.log"
            main.write_text("old", encoding="utf-8")
            (Path(tmp) / "ark_curser.log.1").write_text("older", encoding="utf-8")
            rotate_logs_on_startup(main, backups=0, auto_delete=True)
            self.assertFalse(main.exists())
            self.assertEqual(list(Path(tmp).glob("ark_curser.log*")), [])

    def test_zero_backup_count_removes_backups_when_main_log_missing(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "ark_curser.log.1").write_text("older", encoding="utf-8")
            (Path(tmp) / "ark_curser.log.2").write_text("old", encoding="utf-8")
            rotate_logs_on_startup(Path(tmp) / "ark_curser.log", backups=0, auto_delete=True)
            self.assertEqual(list(Path(tmp).glob("ark_curser.log*")), [])


if __name__ == "__main__":
    unittest.main()
