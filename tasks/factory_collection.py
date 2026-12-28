"""
Low-priority automatic collection of ready factory products.

This routine runs only in a long idle gap after a successful UNCURSE, before the
protocol sleeps until the next CURSE. It opens the base notification strip and
taps only the factory cube icon; it never uses a global "collect all" action and
never taps other notification icons (for example, Trading Post order-ready).
"""

import time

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
            f"Template {TP_TEMPLATE} is not installed; cannot specifically detect "
            "a Trading Post order-ready notification (only the factory icon is tapped)",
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


def _factory_icon_absent_stable(timeout: float) -> bool:
    """Require two consecutive fresh frames without the factory cube icon."""
    deadline = time.monotonic() + timeout
    absent_samples = 0
    while True:
        clear_screenshot_cache()
        shot = get_cached_screenshot()
        if shot is not None:
            if factory_notification_match(shot) is None:
                absent_samples += 1
                if absent_samples >= 2:
                    return True
            else:
                absent_samples = 0
        if time.monotonic() >= deadline:
            return False
        time.sleep(VERIFY_POLL_INTERVAL)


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


def collect_factory_products() -> bool:
    """Run one factory collection pass from a safe base state.

    Returns False on navigation/verification failure or when an unexpected
    Trading Post order-ready notification is detected. A pass with no factory
    notification to collect is a clean no-op and returns True.
    """
    if not reach_base():
        logger.warning("Factory collection: failed to reach base overview")
        return False

    screenshot = get_cached_screenshot(force_fresh=True)
    if screenshot is None:
        logger.warning("Factory collection: no screenshot at base overview")
        return False

    bell = find_best_match(
        screenshot,
        BELL_TEMPLATE,
        MATCH_THRESHOLD,
        region=BELL_REGION,
    )
    if bell is None:
        logger.info("Factory collection: notification bell not found; skipping")
        return False

    if not adb_tap(bell["x"], bell["y"]):
        logger.warning("Factory collection: failed to tap notification bell")
        return False

    panel_opened = wait_until(
        lambda: notification_panel_visible(get_cached_screenshot()),
        timeout=PANEL_TIMEOUT,
        description="notification panel open",
    )
    if not panel_opened:
        logger.info("Factory collection: notification panel did not open; skipping")
        return False

    try:
        wait_until(
            lambda: _notification_icons_ready(get_cached_screenshot()),
            timeout=ICON_WAIT_TIMEOUT,
            description="notification icons",
        )

        screenshot = get_cached_screenshot(force_fresh=True)
        if screenshot is None:
            logger.warning("Factory collection: no screenshot of notification panel")
            return False

        if _tp_notification_match(screenshot) is not None:
            logger.warning(
                "Factory collection aborted: Trading Post order-ready notification "
                "is present; leaving it for the Trading Post flow"
            )
            return False

        if factory_notification_match(screenshot) is None:
            logger.info("Factory collection: no factory-ready notification; skipping")
            return True

        for attempt in range(1, TAP_ATTEMPTS + 1):
            screenshot = get_cached_screenshot(force_fresh=True)
            if screenshot is None:
                continue

            if _tp_notification_match(screenshot) is not None:
                logger.warning(
                    "Factory collection aborted: Trading Post order-ready notification "
                    "is present; leaving it for the Trading Post flow"
                )
                return False

            match = factory_notification_match(screenshot)
            if match is None:
                logger.debug("Factory notification icon already gone")
                return True

            logger.info(
                f"Collecting factory products via notification icon "
                f"(attempt {attempt}/{TAP_ATTEMPTS})"
            )
            if not adb_tap(match["x"], match["y"]):
                logger.warning("Factory collection: failed to tap factory notification icon")
                continue

            if _factory_icon_absent_stable(VERIFY_TIMEOUT):
                logger.info("Factory collection complete: factory notification icon cleared")
                return True

            logger.warning(
                f"Factory notification icon still present after attempt "
                f"{attempt}/{TAP_ATTEMPTS}"
            )

        logger.error("Factory collection failed: factory notification icon remained after retries")
        return False
    finally:
        _close_notification_panel()
