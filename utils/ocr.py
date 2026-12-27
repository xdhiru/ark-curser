"""
OCR utilities using EasyOCR (initialized eagerly at app startup in main.py).
"""

import re
import time
import cv2
import numpy as np
from typing import Optional, List, Tuple, Iterable
from difflib import SequenceMatcher
from pathlib import Path
from utils.config_loader import get_config_value
from utils.adb import get_cached_screenshot
from utils.logger import logger

# Reader is initialized at startup (main.py); kept as a fallback if that fails
USE_GPU = get_config_value("use_gpu", False)
_reader = None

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

# Regex
_DIGITS = re.compile(r'[^0-9]')
_ALPHANUM = re.compile(r'[^A-Za-z0-9]')


def _tight_text_crop(image: np.ndarray, padding: int = 4) -> np.ndarray:
    """Crop a screenshot region down to its visible text.

    EasyOCR spends most of its time in the CRAFT text detector, whose cost
    grows with the image area. Cropping a mostly-empty 550x150 scan region to
    the actual glyphs cuts timer reads from ~250ms to ~60ms.
    """
    if image is None or image.size == 0:
        return image
    try:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
        _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if cv2.countNonZero(mask) > mask.size * 0.5:
            mask = cv2.bitwise_not(mask)

        num, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        if num <= 1:
            return image

        min_x = min_y = None
        max_x = max_y = None
        for idx in range(1, num):
            x, y, w, h, area = stats[idx]
            if area < 6 or h < 4 or w < 2:
                continue
            if min_x is None:
                min_x, min_y, max_x, max_y = x, y, x + w, y + h
            else:
                min_x = min(min_x, x)
                min_y = min(min_y, y)
                max_x = max(max_x, x + w)
                max_y = max(max_y, y + h)

        if min_x is None:
            return image
        h_img, w_img = gray.shape[:2]
        x1 = max(0, min_x - padding)
        y1 = max(0, min_y - padding)
        x2 = min(w_img, max_x + padding)
        y2 = min(h_img, max_y + padding)
        if x2 <= x1 or y2 <= y1:
            return image
        cropped = image[y1:y2, x1:x2]
        return cropped if cropped.size else image
    except Exception:
        return image


def get_ocr_reader():
    """Return the EasyOCR reader, creating it if startup initialization failed."""
    global _reader
    if _reader is None:
        start = time.monotonic()
        logger.info("Initializing EasyOCR reader (one-time load)...")
        import easyocr
        _reader = easyocr.Reader(['en'], gpu=USE_GPU)
        logger.info(f"EasyOCR ready in {time.monotonic() - start:.2f}s")
    return _reader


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
    # 00:00:00 usually means an OCR misread / transition frame, not a fresh order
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
    digits (e.g. "44") are split at the midpoint. Returns None so the caller
    can fall back to EasyOCR if the layout is unfamiliar.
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
    """Fast digit-template-only timer read; never falls back to EasyOCR."""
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
    screen = screenshot if screenshot is not None else get_cached_screenshot()
    if screen is None:
        return None

    crop = screen[y1:y2, x1:x2]
    if crop.size == 0:
        return None

    # Fast path: fixed-font digit template matching (no EasyOCR init/torch cost)
    try:
        fast_timer = _read_timer_with_digit_templates(crop)
    except Exception:
        fast_timer = None
    if fast_timer is not None:
        return fast_timer

    reader = get_ocr_reader()
    result = reader.readtext(
        _tight_text_crop(crop),
        detail=0,
        allowlist='0123456789',
        paragraph=False,
        decoder='greedy',
        beamWidth=1,
    )

    text = _DIGITS.sub('', "".join(result))
    return _parse_hhmmss(text)


def read_text_from_image(
    image: np.ndarray, x1: int, y1: int, x2: int, y2: int
) -> Optional[str]:
    """Reads text from a specific region of an image."""
    crop = image[y1:y2, x1:x2]
    if crop.size == 0:
        return None
    reader = get_ocr_reader()
    result = reader.readtext(
        _tight_text_crop(crop),
        detail=0,
        paragraph=False,
        decoder='greedy',
        beamWidth=1,
    )

    clean = _ALPHANUM.sub('', "".join(result))
    return clean if clean else None


def resolve_known_text(
    text: Optional[str], candidates: Iterable[str], cutoff: float = 0.72
) -> Optional[str]:
    """Map noisy OCR text onto a known name (returns None if no close match)."""
    if not text:
        return None
    norm = _ALPHANUM.sub('', text).lower()
    if not norm:
        return None
    best = None
    best_score = 0.0
    for candidate in candidates:
        cand_norm = _ALPHANUM.sub('', candidate).lower()
        if cand_norm == norm:
            return candidate
        score = SequenceMatcher(None, norm, cand_norm).ratio()
        if score > best_score:
            best_score = score
            best = candidate
    return best if best_score >= cutoff else None


def find_text_coordinates(
    target: str,
    threshold: float = 0.6,
    screenshot: Optional[np.ndarray] = None,
    region: Optional[Tuple[int, int, int, int]] = None,
) -> Optional[List[Tuple[int, int]]]:
    """Finds screen coordinates of specific text (optionally restricted to a region)."""
    screen = screenshot if screenshot is not None else get_cached_screenshot()
    if screen is None:
        return None

    ox, oy = 0, 0
    crop = screen
    if region is not None:
        x1, y1, x2, y2 = region
        crop = screen[y1:y2, x1:x2]
        ox, oy = x1, y1
        if crop.size == 0:
            return None

    reader = get_ocr_reader()
    results = reader.readtext(
        crop,
        detail=1,
        decoder='greedy',
        beamWidth=1,
        batch_size=4,
    )
    target_clean = target.lower().strip()

    matches = []
    best_score = -1.0

    for bbox, text, conf in results:
        if conf < 0.3:
            continue

        score = SequenceMatcher(None, target_clean, text.lower().strip()).ratio()
        if score >= threshold:
            # Calculate Center
            (tl, tr, br, bl) = bbox
            center_x = int((tl[0] + br[0]) / 2) + ox
            center_y = int((tl[1] + br[1]) / 2) + oy

            if score > best_score:
                matches = [(center_x, center_y)]
                best_score = score
            elif score == best_score:
                matches.append((center_x, center_y))

    return matches if matches else None
