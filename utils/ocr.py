"""
Template-based timer digit recognition utilities.

Order timers are read by matching the fixed-font digit templates in
``Templates/timer-digit-0..9.png`` against a tight crop of the timer region.
No OCR engine or ML runtime is required.
"""

import cv2
import numpy as np
from typing import Optional, List, Tuple
from pathlib import Path
from utils.config_loader import get_config_value
from utils.adb import get_cached_screenshot
from utils.logger import logger

# Timer digit templates (fixed-font digits captured from the order timer).
# Resolved through template_path with config/user_templates overriding core.
_BASE_DIR = Path(__file__).resolve().parents[1]
_TIMER_DIGIT_SIZE = (20, 28)
_TIMER_DIGIT_MIN_SCORE = 0.55
_DIGIT_TEMPLATES: dict = {}


def _timer_digit_dirs() -> List[Path]:
    return [
        _BASE_DIR / "config" / "user_templates",
        _BASE_DIR / str(get_config_value("template_path", "Templates")),
    ]


def _find_timer_digit_path(digit: int, dirs: Optional[List[Path]] = None) -> Optional[Path]:
    for folder in (dirs if dirs is not None else _timer_digit_dirs()):
        path = Path(folder) / f"timer-digit-{digit}.png"
        if path.exists():
            return path
    return None


def _parse_hhmmss(text: str) -> Optional[int]:
    if len(text) != 6:
        return None
    try:
        h, m, s = int(text[:2]), int(text[2:4]), int(text[4:6])
    except ValueError:
        return None
    if not (0 <= h < 24 and 0 <= m < 60 and 0 <= s < 60):
        return None
    total = h * 3600 + m * 60 + s
    # 00:00:00 usually means a misread / transition frame, not a fresh order
    if total <= 0:
        return None
    return total


def _load_timer_digit_templates(dirs: Optional[List[Path]] = None) -> dict:
    if _DIGIT_TEMPLATES:
        return _DIGIT_TEMPLATES
    for digit in range(10):
        path = _find_timer_digit_path(digit, dirs=dirs)
        if path is None:
            logger.warning(f"Timer digit template missing: timer-digit-{digit}.png")
            continue
        img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        tpl = cv2.resize(img, _TIMER_DIGIT_SIZE, interpolation=cv2.INTER_AREA)
        _DIGIT_TEMPLATES[str(digit)] = tpl.astype(np.float32) / 255.0
    return _DIGIT_TEMPLATES


def _normalize_digit_glyph(glyph: np.ndarray) -> np.ndarray:
    resized = cv2.resize(glyph, _TIMER_DIGIT_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)
    return (resized - resized.min()) / (resized.max() - resized.min() + 1e-6)


def _read_timer_with_digit_templates(crop: np.ndarray) -> Optional[int]:
    """Read the fixed-font order timer by matching digit templates.

    Segmentation uses connected components on bright glyphs; merged adjacent
    digits (e.g. "44") are split at the midpoint.
    """
    templates = _load_timer_digit_templates()
    if len(templates) != 10 or crop.size == 0:
        return None

    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    mask = (gray > 115).astype(np.uint8) * 255
    num, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)

    glyphs: List[Tuple[int, np.ndarray]] = []
    for idx in range(1, num):
        x, y, w, h, area = stats[idx]
        if not (15 <= h <= 28 and 4 <= w <= 45 and area >= 15):
            continue
        x, y, w, h = int(x), int(y), int(w), int(h)
        if w > 22:
            mid = x + w // 2
            glyphs.append((x, gray[y:y + h, x:mid]))
            glyphs.append((mid, gray[y:y + h, mid:x + w]))
        else:
            glyphs.append((x, gray[y:y + h, x:x + w]))

    if len(glyphs) != 6:
        return None

    glyphs.sort(key=lambda item: item[0])
    digits = []
    for _, glyph in glyphs:
        norm = _normalize_digit_glyph(glyph).ravel()
        if float(np.std(norm)) < 1e-6:
            return None
        best_digit = None
        best_score = -1.0
        for digit, tpl in templates.items():
            template_flat = tpl.ravel()
            if float(np.std(template_flat)) < 1e-6:
                continue
            score = float(np.corrcoef(norm, template_flat)[0, 1])
            if np.isfinite(score) and score > best_score:
                best_score = score
                best_digit = digit
        if best_digit is None or best_score < _TIMER_DIGIT_MIN_SCORE:
            return None
        digits.append(best_digit)

    return _parse_hhmmss("".join(digits))


def read_timer_digits_from_region(
    x1: int, y1: int, x2: int, y2: int,
    screenshot: Optional[np.ndarray] = None,
) -> Optional[int]:
    """Fast digit-template-only timer read."""
    screen = screenshot if screenshot is not None else get_cached_screenshot()
    if screen is None:
        return None
    crop = screen[y1:y2, x1:x2]
    if crop.size == 0:
        return None
    try:
        return _read_timer_with_digit_templates(crop)
    except Exception:
        return None


def read_timer_from_region(
    x1: int, y1: int, x2: int, y2: int,
    screenshot: Optional[np.ndarray] = None,
) -> Optional[int]:
    """Reads HHMMSS timer and returns seconds."""
    return read_timer_digits_from_region(x1, y1, x2, y2, screenshot=screenshot)
