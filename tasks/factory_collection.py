"""
Low-priority collection of ready factory products and missed Trading Post orders.

This routine runs only in a long idle gap after a successful UNCURSE, before the
protocol sleeps until the next CURSE. It opens the base notification strip and
taps the factory cube icon and/or the Trading Post order icon if present. If a
Trading Post order was collected, the protocol restarts the full TP scan so all
order timers and schedules are rebuilt from scratch.
"""

import time
from dataclasses import dataclass

from tasks.navigation import reach_base, tap_coord
from utils.adb import adb_tap, clear_screenshot_cache, get_cached_screenshot
from utils.click_helper import wait_until
from utils.config_loader import get_config_value
from utils.logger import logger
from utils.vision import find_best_match, template_available

SCREEN_COORDS = get_config_value("screen_coordinates", {})

BELL_TEMPLATE = "base-notification-bell"
FACTORY_TEMPLATE = "notification-factory-ready"
TP_TEMPLATE = "notification-tp-order-ready"

BELL_REGION = tuple(
    SCREEN_COORDS.get("base_notification_bell_region", [1680, 70, 1920, 210])
)
NOTIFICATION_BAR_REGION = tuple(
    SCREEN_COORDS.get("notification_bar_region", [0, 960, 1920, 1080])
)
BELL_BUTTON = tuple(SCREEN_COORDS.get("base_notification_button", [1835, 140]))

MATCH_THRESHOLD = float(get_config_value("factory_collection.match_threshold", 0.82))
ICON_WAIT_TIMEOUT = float(get_config_value("factory_collection.icon_wait_timeout", 3.0))
VERIFY_TIMEOUT = float(get_config_value("factory_collection.verify_timeout", 8.0))
VERIFY_POLL_INTERVAL = 0.15
PANEL_TIMEOUT = 3.0
TAP_ATTEMPTS = 2
PANEL_DARK_MEAN_THRESHOLD = 130.0
_TEMPLATE_WARNED = set()


@dataclass(frozen=True)
class CollectionResult:
    success: bool
    factory_collected: bool = False
    tp_orders_collected: bool = False

    def __bool__(self):
        return self.success


def _warn_template_once(name: str, message: str) -> None:
    if name not in _TEMPLATE_WARNED:
        _TEMPLATE_WARNED.add(name)
        logger.warning(message)


def factory_notification_match(screenshot):
    """Return the best match for the factory cube icon in the bottom strip."""
    if screenshot is None:
        return None
    return find_best_match(
        screenshot,
        FACTORY_TEMPLATE,
        MATCH_THRESHOLD,
        region=NOTIFICATION_BAR_REGION,
        use_roi_hint=False,
    )


def _tp_notification_match(screenshot):
    if screenshot is None:
        return None
    if not template_available(TP_TEMPLATE):
        _warn_template_once(
            TP_TEMPLATE,
            f"Template {TP_TEMPLATE} is not installed; cannot detect "
            "Trading Post order-ready notifications",
        )
        return None
    return find_best_match(
        screenshot,
        TP_TEMPLATE,
        MATCH_THRESHOLD,
        region=NOTIFICATION_BAR_REGION,
        use_roi_hint=False,
    )


def notification_panel_visible(screenshot=None) -> bool:
    """Return True when the dark bottom notification strip is showing."""
    shot = screenshot if screenshot is not None else get_cached_screenshot()
    if shot is None:
        return False
    x1, y1, x2, y2 = [int(v) for v in NOTIFICATION_BAR_REGION]
    h, w = shot.shape[:2]
    x1, x2 = max(0, x1), min(w, x2)
    y1, y2 = max(0, y1), min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return False
    strip = shot[y1:y2, x1:x2]
    if strip.size == 0:
        return False
    return float(strip.mean()) < PANEL_DARK_MEAN_THRESHOLD


def _notification_icons_ready(screenshot) -> bool:
    return (
        factory_notification_match(screenshot) is not None
        or _tp_notification_match(screenshot) is not None
    )


def _icon_absent_stable(match_fn, timeout: float) -> bool:
    """Require two consecutive fresh frames without the matched icon."""
    deadline = time.monotonic() + timeout
    absent_samples = 0
    while True:
        clear_screenshot_cache()
        shot = get_cached_screenshot()
        if shot is not None:
            if match_fn(shot) is None:
                absent_samples += 1
                if absent_samples >= 2:
                    return True
            else:
                absent_samples = 0
        if time.monotonic() >= deadline:
            return False
        time.sleep(VERIFY_POLL_INTERVAL)


def _factory_icon_absent_stable(timeout: float) -> bool:
    return _icon_absent_stable(factory_notification_match, timeout)


def _tp_icon_absent_stable(timeout: float) -> bool:
    return _icon_absent_stable(_tp_notification_match, timeout)


def _collect_notification_icon(match_fn, verify_fn, label: str) -> str:
    """Collect one notification icon and verify it disappears.

    Returns "absent" when no icon was present, "collected" when the icon was
    tapped and verified gone, or "failed" after bounded retries.
    """
    attempted = False
    for attempt in range(1, TAP_ATTEMPTS + 1):
        clear_screenshot_cache()
        screenshot = get_cached_screenshot()
        if screenshot is None:
            continue
        match = match_fn(screenshot)
        if match is None:
            return "collected" if attempted else "absent"

        attempted = True
        logger.info(
            f"Collecting {label} via notification icon "
            f"(attempt {attempt}/{TAP_ATTEMPTS})"
        )
        if not adb_tap(match["x"], match["y"]):
            logger.warning(f"Failed to tap {label} notification icon")
            continue

        if verify_fn(VERIFY_TIMEOUT):
            logger.info(f"{label} collection complete: notification icon cleared")
            return "collected"

        logger.warning(
            f"{label} notification icon still present after attempt "
            f"{attempt}/{TAP_ATTEMPTS}"
        )

    clear_screenshot_cache()
    screenshot = get_cached_screenshot()
    if screenshot is not None and match_fn(screenshot) is None:
        logger.info(f"{label} collection complete: notification icon cleared")
        return "collected"
    logger.error(f"{label} collection failed: notification icon remained after retries")
    return "failed"


def _close_notification_panel() -> None:
    shot = get_cached_screenshot(force_fresh=True)
    if shot is None or not notification_panel_visible(shot):
        return

    if not tap_coord("base_notification_button"):
        adb_tap(BELL_BUTTON[0], BELL_BUTTON[1])

    wait_until(
        lambda: not notification_panel_visible(get_cached_screenshot()),
        timeout=PANEL_TIMEOUT,
        description="notification panel close",
    )


def collect_factory_products() -> CollectionResult:
    """Collect ready factory and/or missed Trading Post orders from the bell.

    ``tp_orders_collected`` is True only when a Trading Post order icon was
    actually tapped and verified gone; callers must then rescan all TP timers.
    """
    if not reach_base():
        logger.warning("Notification collection: failed to reach base overview")
        return CollectionResult(False)

    screenshot = get_cached_screenshot(force_fresh=True)
    if screenshot is None:
        logger.warning("Notification collection: no screenshot at base overview")
        return CollectionResult(False)

    bell = find_best_match(
        screenshot,
        BELL_TEMPLATE,
        MATCH_THRESHOLD,
        region=BELL_REGION,
    )
    if bell is None:
        logger.info("Notification collection: notification bell not found; skipping")
        return CollectionResult(False)

    if not adb_tap(bell["x"], bell["y"]):
        logger.warning("Notification collection: failed to tap notification bell")
        return CollectionResult(False)

    panel_opened = wait_until(
        lambda: notification_panel_visible(get_cached_screenshot()),
        timeout=PANEL_TIMEOUT,
        description="notification panel open",
    )
    if not panel_opened:
        logger.info("Notification collection: notification panel did not open; skipping")
        return CollectionResult(False)

    try:
        wait_until(
            lambda: _notification_icons_ready(get_cached_screenshot()),
            timeout=ICON_WAIT_TIMEOUT,
            description="notification icons",
        )

        factory_status = _collect_notification_icon(
            factory_notification_match,
            _factory_icon_absent_stable,
            "Factory product",
        )
        # Re-detect the TP icon from a fresh frame: removing the factory entry
        # can shift the remaining notification icons horizontally.
        tp_status = _collect_notification_icon(
            _tp_notification_match,
            _tp_icon_absent_stable,
            "Trading Post order",
        )
        factory_collected = factory_status == "collected"
        tp_collected = tp_status == "collected"
        success = factory_status != "failed" and tp_status != "failed"
        if success and not factory_collected and not tp_collected:
            logger.info("Notification collection: no factory or TP-ready notification; skipping")
        return CollectionResult(
            success=success,
            factory_collected=factory_collected,
            tp_orders_collected=tp_collected,
        )
    finally:
        _close_notification_panel()
