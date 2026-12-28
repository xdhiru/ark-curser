import os
import unittest
from pathlib import Path

import yaml

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "config" / "settings.yaml"


class TestSettings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(SETTINGS, "r", encoding="utf-8") as f:
            cls.settings = yaml.safe_load(f)

    def test_portable_and_runtime_keys_present(self):
        for key in (
            "adb_path",
            "adb_command_timeout",
            "device_ip",
            "template_path",
            "screencap_method",
            "screenshot_cache_seconds",
            "stability_detection_interval_ms",
            "curse_execution_buffer",
            "curse_prelay",
            "uncurse_delay",
            "stay_inside_tp",
            "worker_confirmation_timeout",
            "worker_confirmation_retap_interval",
            "worker_deselect_timeout",
            "worker_deselect_retap_interval",
            "worker_selection_timeout",
            "worker_selection_max_attempts",
        ):
            with self.subTest(key=key):
                self.assertIn(key, self.settings)

    def test_template_path_points_to_templates_dir(self):
        template_path = ROOT / self.settings["template_path"]
        self.assertTrue((template_path / "char-name-proviso.png").exists())

    def test_operator_category_icons_match_settings(self):
        coords = self.settings["screen_coordinates"]["operator_category_icons"]
        for category, coord in coords.items():
            with self.subTest(category=category):
                self.assertEqual(len(coord), 2)
                self.assertTrue(
                    (ROOT / "Templates" / f"operator-categories-{category}-icon.png").exists()
                )

    def test_worker_grid_region_covers_first_column(self):
        left, top, right, bottom = self.settings["screen_coordinates"]["worker_grid_region"]
        self.assertLessEqual(left, 590)
        self.assertGreater(right, left)
        self.assertGreater(bottom, top)

    def test_worker_selection_coordinates_present(self):
        coords = self.settings["screen_coordinates"]
        self.assertEqual(len(coords["worker_selection_grid_region"]), 4)
        rows = coords["worker_selection_border_rows"]
        self.assertEqual(len(rows), 2)
        self.assertLess(rows[0], rows[1])
        self.assertGreater(coords["worker_selection_border_tolerance"], 0)

    def test_direct_tp_switch_config_present(self):
        self.assertIn("direct_tp_switch", self.settings)
        self.assertGreater(self.settings["tp_direct_switch_timeout"], 0)
        coords = self.settings["screen_coordinates"]
        positions = coords["tp_sidebar_tab_positions"]
        self.assertGreaterEqual(len(positions), 3)
        for pos in positions:
            self.assertEqual(len(pos), 2)
        self.assertEqual(len(coords["tp_sidebar_active_x_range"]), 2)
        self.assertGreater(coords["tp_sidebar_active_min_cyan_fraction"], 0)


    def test_factory_collection_config_and_templates_present(self):
        cfg = self.settings.get("factory_collection")
        self.assertIsInstance(cfg, dict)
        self.assertIsInstance(cfg.get("enabled"), bool)
        self.assertGreater(cfg.get("cooldown_seconds", 0), 0)
        self.assertGreater(cfg.get("icon_wait_timeout", 0), 0)
        self.assertGreater(cfg.get("verify_timeout", 0), 0)
        coords = self.settings["screen_coordinates"]
        self.assertEqual(len(coords["base_notification_bell_region"]), 4)
        self.assertEqual(len(coords["base_notification_button"]), 2)
        self.assertEqual(len(coords["notification_bar_region"]), 4)
        for name in (
            "base-notification-bell",
            "notification-factory-ready",
            "notification-tp-order-ready",
        ):
            with self.subTest(template=name):
                self.assertTrue((ROOT / "Templates" / f"{name}.png").exists())

    def test_worker_state_config_present(self):
        cfg = self.settings.get("worker_state")
        self.assertIsInstance(cfg, dict)
        self.assertTrue(cfg.get("save_file"))

    def test_production_timing_matches_code_constants(self):
        from tasks.handle_trading_posts import (
            CURSE_EXECUTION_BUFFER,
            CURSE_PRELAY,
            CURSE_CONFLICT_THRESHOLD,
        )
        if self.settings.get("currently_testing"):
            self.skipTest("currently_testing overrides buffer")
        self.assertEqual(self.settings["curse_execution_buffer"], 60)
        self.assertEqual(self.settings["curse_prelay"], 40)
        self.assertEqual(CURSE_EXECUTION_BUFFER, 60)
        self.assertEqual(CURSE_PRELAY, 40)
        self.assertEqual(CURSE_CONFLICT_THRESHOLD, 240)

    def test_config_loader_fails_fast_on_missing_or_corrupt_config(self):
        from unittest import mock
        import utils.config_loader as cl

        original_cache = cl._config_cache
        try:
            with mock.patch("builtins.open", side_effect=OSError("missing")):
                cl._config_cache = None
                with self.assertRaises(RuntimeError):
                    cl.load_config()
            with mock.patch("builtins.open", mock.mock_open(read_data="")), \
                    mock.patch.object(cl.yaml, "safe_load", return_value=None):
                cl._config_cache = None
                with self.assertRaises(RuntimeError):
                    cl.load_config()
        finally:
            cl._config_cache = original_cache


if __name__ == "__main__":
    unittest.main()
