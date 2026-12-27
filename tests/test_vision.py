import os
import unittest

import numpy as np

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

from utils import vision


class TestVision(unittest.TestCase):
    def setUp(self):
        vision._MATCH_HINTS.clear()

    def _screen_with(self, template_name: str, pos):
        tpl = vision._load_template(template_name)
        self.assertIsNotNone(tpl)
        h, w = tpl.shape[:2]
        screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
        x, y = pos
        screen[y:y + h, x:x + w] = tpl[:, :, None]
        return screen, w, h

    def test_find_best_match_and_roi(self):
        x, y = 1200, 850
        screen, w, h = self._screen_with("char-name-proviso", (x, y))

        match = vision.find_best_match(screen, "char-name-proviso")
        self.assertIsNotNone(match)
        self.assertGreater(match["confidence"], 0.99)
        self.assertAlmostEqual(match["x"], x + w // 2, delta=1)
        self.assertAlmostEqual(match["y"], y + h // 2, delta=1)

        hit = vision.find_best_match(screen, "char-name-proviso", region=(1100, 750, 1400, 950))
        self.assertIsNotNone(hit)
        miss = vision.find_best_match(screen, "char-name-proviso", region=(0, 0, 300, 300))
        self.assertIsNone(miss)
        self.assertFalse(vision.template_present(screen, "char-name-proviso", region=(0, 0, 300, 300)))

    def test_find_templates_in_region(self):
        x, y = 800, 500
        screen, _, _ = self._screen_with("char-name-proviso", (x, y))
        found = vision.find_templates_in_region(
            screen,
            ["char-name-proviso", "char-name-quartz"],
            region=(590, 230, 1830, 1040),
        )
        self.assertIn("char-name-proviso", found)
        self.assertNotIn("char-name-quartz", found)
        self.assertAlmostEqual(found["char-name-proviso"]["x"], x + 40, delta=80)

    def test_missing_template_returns_none(self):
        screen = np.zeros((100, 100, 3), dtype=np.uint8)
        self.assertIsNone(vision.find_best_match(screen, "template-that-does-not-exist"))
        self.assertFalse(vision.template_present(screen, "template-that-does-not-exist"))


if __name__ == "__main__":
    unittest.main()
