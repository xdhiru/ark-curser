import os
import unittest
from pathlib import Path

import cv2
import numpy as np

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

from utils.ocr import (
    _parse_hhmmss,
    _read_timer_with_digit_templates,
    _tight_text_crop,
    read_timer_from_region,
    resolve_known_text,
    _TIMER_DIGIT_SIZE,
)

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "Templates"


def _render_timer(digits: str) -> np.ndarray:
    """Compose a synthetic 6-digit timer crop from the real digit templates."""
    canvas = np.zeros((40, 140), dtype=np.uint8)
    for i, digit in enumerate(digits):
        tpl = cv2.imread(str(TEMPLATES / f"timer-digit-{digit}.png"), cv2.IMREAD_GRAYSCALE)
        tpl = cv2.resize(tpl, _TIMER_DIGIT_SIZE, interpolation=cv2.INTER_AREA)
        x, y = 5 + i * 22, 6
        canvas[y:y + 28, x:x + 20] = tpl
    return cv2.cvtColor(canvas, cv2.COLOR_GRAY2BGR)


class TestTimerOCR(unittest.TestCase):
    def test_parse_hhmmss_valid_and_invalid(self):
        self.assertEqual(_parse_hhmmss("012345"), 1 * 3600 + 23 * 60 + 45)
        self.assertEqual(_parse_hhmmss("235959"), 23 * 3600 + 59 * 60 + 59)
        for invalid in ("", "12345", "1234567", "000000", "006000", "240000", "12ab56"):
            with self.subTest(invalid=invalid):
                self.assertIsNone(_parse_hhmmss(invalid))

    def test_digit_template_fast_path(self):
        crop = _render_timer("012345")
        self.assertEqual(_read_timer_with_digit_templates(crop), 5025)
        self.assertIsNone(_read_timer_with_digit_templates(_render_timer("000000")))

    def test_read_timer_from_region_uses_fast_path(self):
        full = np.zeros((100, 200, 3), dtype=np.uint8)
        full[20:60, 30:170] = _render_timer("012345")
        self.assertEqual(read_timer_from_region(30, 20, 170, 60, screenshot=full), 5025)

    def test_tight_text_crop_reduces_empty_border(self):
        image = np.zeros((100, 200, 3), dtype=np.uint8)
        image[40:60, 80:120] = 255
        cropped = _tight_text_crop(image)
        self.assertLess(cropped.shape[0], image.shape[0])
        self.assertLess(cropped.shape[1], image.shape[1])
        self.assertGreater(cropped.size, 0)

    def test_timer_digit_templates_use_configured_dirs_and_user_override(self):
        import shutil
        import tempfile
        import utils.ocr as ocr

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            user_dir = tmp_path / "user_templates"
            core_dir = tmp_path / "custom_templates"
            user_dir.mkdir()
            shutil.copytree(TEMPLATES, core_dir)
            override = cv2.imread(str(TEMPLATES / "timer-digit-1.png"), cv2.IMREAD_GRAYSCALE)
            cv2.imwrite(str(user_dir / "timer-digit-0.png"), override)

            old_cached = ocr._DIGIT_TEMPLATES
            try:
                ocr._DIGIT_TEMPLATES = {}
                loaded = ocr._load_timer_digit_templates([user_dir, core_dir])
                self.assertEqual(len(loaded), 10)
                self.assertTrue(np.allclose(loaded["0"], loaded["1"]))
                # Core digit 0 differs from the user override (digit 1 image)
                self.assertFalse(np.allclose(loaded["0"], ocr._normalize_digit_glyph(
                    cv2.imread(str(core_dir / "timer-digit-0.png"), cv2.IMREAD_GRAYSCALE)
                )))
            finally:
                ocr._DIGIT_TEMPLATES = old_cached

    def test_resolve_known_text_fuzzy_match(self):
        self.assertEqual(resolve_known_text("P0zemka", ["Pozemka", "Jaye"]), "Pozemka")
        self.assertEqual(resolve_known_text("proviso", ["Proviso", "Quartz"]), "Proviso")
        self.assertIsNone(resolve_known_text("", ["Proviso"]))
        self.assertIsNone(resolve_known_text("Zzzzzz", ["Proviso", "Quartz"]))


if __name__ == "__main__":
    unittest.main()
