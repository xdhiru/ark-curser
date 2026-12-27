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


if __name__ == "__main__":
    unittest.main()
