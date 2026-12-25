"""
Template matching utilities.
"""

import cv2
import numpy as np
from pathlib import Path
from typing import List, Dict, Optional, Iterable, Tuple
from utils.adb import get_cached_screenshot
from utils.logger import logger
from utils.config_loader import get_config_value

# Dynamic Paths
BASE_DIR = Path(__file__).resolve().parents[1]
USER_TEMPLATES = BASE_DIR / "config" / "user_templates"
CORE_TEMPLATES = BASE_DIR / "Templates"

_CACHE = {}
_MISSING_TEMPLATES = set()
# Cache the grayscale version of the current screenshot (avoids re-converting for every match)
_GRAY_CACHE = [None, None]


def _load_template(name: str) -> Optional[np.ndarray]:
    if name in _CACHE:
        return _CACHE[name]

    # Try User, then Core
    for folder in [USER_TEMPLATES, CORE_TEMPLATES]:
        path = folder / f"{name}.png"
        if path.exists():
            img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if img is not None:
                _CACHE[name] = img
                return img

    if name not in _MISSING_TEMPLATES:
        _MISSING_TEMPLATES.add(name)
        logger.error(f"Template missing: {name}")
    return None


def to_gray(screen: np.ndarray) -> Optional[np.ndarray]:
    """Convert to grayscale, caching the last conversion."""
    if screen is None:
        return None
    if screen is _GRAY_CACHE[0] and _GRAY_CACHE[1] is not None:
        return _GRAY_CACHE[1]
    gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY) if len(screen.shape) == 3 else screen
    _GRAY_CACHE[0] = screen
    _GRAY_CACHE[1] = gray
    return gray


def _prepare_crop(screen: np.ndarray, region: Optional[Tuple[int, int, int, int]]):
    """Return (gray_crop, x_offset, y_offset)."""
    gray = to_gray(screen)
    if gray is None:
        return None, 0, 0
    if region is None:
        return gray, 0, 0

    x1, y1, x2, y2 = [int(v) for v in region]
    h, w = gray.shape[:2]
    x1 = max(0, x1)
    y1 = max(0, y1)
    x2 = min(w, x2)
    y2 = min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return None, 0, 0
    return gray[y1:y2, x1:x2], x1, y1


def _best_location(crop: Optional[np.ndarray], template: Optional[np.ndarray]):
    """Return (score, center_x, center_y) in crop coordinates, or None."""
    if crop is None or template is None:
        return None
    th, tw = template.shape[:2]
    ch, cw = crop.shape[:2]
    if th > ch or tw > cw:
        return None
    res = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    return float(max_val), int(max_loc[0] + tw / 2), int(max_loc[1] + th / 2)


def find_best_match(
    screen: np.ndarray,
    name: str,
    threshold: float = 0.8,
    region: Optional[Tuple[int, int, int, int]] = None,
) -> Optional[Dict]:
    """Find the single best match for a template (fast path using minMaxLoc)."""
    template = _load_template(name)
    if template is None:
        return None
    crop, ox, oy = _prepare_crop(screen, region)
    best = _best_location(crop, template)
    if best is None:
        return None
    score, cx, cy = best
    if score < threshold:
        return None
    return {"x": cx + ox, "y": cy + oy, "confidence": score}


def template_present(
    screen: np.ndarray,
    name: str,
    threshold: float = 0.8,
    region: Optional[Tuple[int, int, int, int]] = None,
) -> bool:
    return find_best_match(screen, name, threshold, region) is not None


def find_template_in_image(
    screen: np.ndarray,
    name: str,
    threshold: float = 0.8,
    region: Optional[Tuple[int, int, int, int]] = None,
) -> List[Dict]:
    """Find all matches in provided image (optionally restricted to a region)."""
    template = _load_template(name)
    if template is None:
        return []

    crop, ox, oy = _prepare_crop(screen, region)
    if crop is None:
        return []

    th, tw = template.shape[:2]
    ch, cw = crop.shape[:2]
    if th > ch or tw > cw:
        return []

    res = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where(res >= threshold)

    matches = []
    for y, x in zip(ys, xs):
        matches.append({
            "x": int(x + tw / 2) + ox,
            "y": int(y + th / 2) + oy,
            "confidence": float(res[y, x]),
        })

    # Filter duplicates (Simple distance check)
    unique = []
    for m in sorted(matches, key=lambda k: k["confidence"], reverse=True):
        if not any(abs(m["x"] - u["x"]) < 10 and abs(m["y"] - u["y"]) < 10 for u in unique):
            unique.append(m)

    return unique


def find_best_template_in_region(
    screen: np.ndarray,
    template_names: Iterable[str],
    region: Optional[Tuple[int, int, int, int]] = None,
    threshold: float = 0.8,
) -> Tuple[Optional[str], Optional[Dict]]:
    """Match several templates against one region and return the best one."""
    crop, ox, oy = _prepare_crop(screen, region)
    if crop is None:
        return None, None

    best_name = None
    best_score = threshold
    best_match = None
    for name in template_names:
        template = _load_template(name)
        best = _best_location(crop, template)
        if best is None:
            continue
        score, cx, cy = best
        if score >= best_score:
            best_score = score
            best_name = name
            best_match = {"x": cx + ox, "y": cy + oy, "confidence": score}

    return best_name, best_match


def find_templates_in_region(
    screen: np.ndarray,
    template_names: Iterable[str],
    region: Optional[Tuple[int, int, int, int]] = None,
    threshold: float = 0.8,
) -> Dict[str, Dict]:
    """Find one best match per template in a region, sharing the cropped gray image."""
    crop, ox, oy = _prepare_crop(screen, region)
    result: Dict[str, Dict] = {}
    if crop is None:
        return result

    for name in template_names:
        template = _load_template(name)
        best = _best_location(crop, template)
        if best is None:
            continue
        score, cx, cy = best
        if score >= threshold:
            result[name] = {"x": cx + ox, "y": cy + oy, "confidence": score}
    return result


def find_template(name: str, threshold: float = 0.8) -> List[Dict]:
    """Capture screen and find template."""
    screen = get_cached_screenshot()
    if screen is None:
        return []
    return find_template_in_image(screen, name, threshold)
