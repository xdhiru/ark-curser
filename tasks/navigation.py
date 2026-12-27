"""
Navigation utilities with adaptive wait optimization.
"""

from utils.adb import adb_tap, adb_back_key, swipe_right, get_cached_screenshot, clear_screenshot_cache
from utils.vision import (
    find_template_in_image,
    find_best_match,
    template_present,
)
from utils.ocr import find_text_coordinates, read_timer_digits_from_region
from utils.click_helper import click_template, click_region, static_wait, adaptive_wait, wait_until
from utils.adaptive_waits import wait_optimizer
from utils.config_loader import get_config_value
from utils.logger import logger
from typing import Optional, List, Dict, Callable, Union, Tuple
import time
import numpy as np

SCREEN_COORDS = get_config_value('screen_coordinates', {})
# ROIs around fixed worker-panel buttons (avoids full-screen template matching)
WORKERS_CONFIRM_REGION = tuple(SCREEN_COORDS.get('tp_workers_confirm_region', [1550, 960, 1770, 1070]))
WORKERS_DESELECT_REGION = tuple(SCREEN_COORDS.get('tp_workers_deselect_region', [620, 960, 900, 1070]))

# Left sidebar TP tab geometry on the TP detail page (01/02/03)
TP_SIDEBAR_TAB_POSITIONS = [
    (int(pos[0]), int(pos[1]))
    for pos in SCREEN_COORDS.get(
        'tp_sidebar_tab_positions', [[90, 318], [90, 440], [90, 562]]
    )
]
TP_SIDEBAR_ACTIVE_X_RANGE = tuple(
    int(v) for v in SCREEN_COORDS.get('tp_sidebar_active_x_range', [10, 95])
)
TP_SIDEBAR_ACTIVE_HALF_HEIGHT = int(
    SCREEN_COORDS.get('tp_sidebar_active_half_height', 30)
)
TP_SIDEBAR_ACTIVE_MIN_CYAN_FRACTION = float(
    SCREEN_COORDS.get('tp_sidebar_active_min_cyan_fraction', 0.25)
)
TP_DIRECT_SWITCH_TIMEOUT = float(get_config_value('tp_direct_switch_timeout', 3.0))
# Header room ID text ("Trading PostB101" / "Trading PostB201" / ...) on the TP detail page.
# A direct tab switch is only considered complete once this region changes from the old TP's ID.
TP_HEADER_ID_REGION = tuple(
    int(v) for v in SCREEN_COORDS.get('tp_header_identifier_region', [645, 40, 865, 85])
)
TP_HEADER_ID_MIN_CHANGED_PIXELS = 100
TP_DIRECT_SWITCH_SETTLE = float(
    get_config_value('tp_direct_switch_settle_seconds', 0.35)
)
TP_TIMER_SCAN_REGION = tuple(
    int(v) for v in SCREEN_COORDS.get('order_timer_scan_region', [450, 450, 1000, 600])
)


def tap_coord(key: str) -> bool:
    """Direct tap for a fixed-position UI element, if configured."""
    coord = SCREEN_COORDS.get(key)
    if coord is None:
        return False
    return adb_tap(int(coord[0]), int(coord[1]))


# ==============================================================================
# 1. State Checks (reuse cached screenshot; cache is invalidated on every input)
# ==============================================================================

def is_home_screen() -> bool:
    """Check if currently on home screen."""
    screenshot = get_cached_screenshot()
    if screenshot is None:
        return False
    return template_present(screenshot, "settings-icon")


def is_base() -> bool:
    """Check if currently at base view (looking for Overview icon)."""
    screenshot = get_cached_screenshot()
    if screenshot is None:
        return False
    return template_present(screenshot, "base-overview-icon")


def is_inside_tp() -> bool:
    """Check if currently at trading post view."""
    screenshot = get_cached_screenshot()
    if screenshot is None:
        return False
    return template_present(screenshot, "check-if-inside-tp")


def is_workers_section_open(screenshot=None) -> bool:
    """Check if the trading post worker selection panel is visible."""
    shot = screenshot if screenshot is not None else get_cached_screenshot()
    if shot is None:
        return False
    if find_best_match(shot, "tp-workers-confirm-button", region=WORKERS_CONFIRM_REGION):
        return True
    return find_best_match(shot, "tp-workers-deselect-all-button", region=WORKERS_DESELECT_REGION) is not None


def _tp_sidebar_tab_cyan_fraction(screenshot, tab_id: int) -> float:
    if screenshot is None or tab_id < 1 or tab_id > len(TP_SIDEBAR_TAB_POSITIONS):
        return 0.0
    try:
        _, center_y = TP_SIDEBAR_TAB_POSITIONS[tab_id - 1]
        x1, x2 = TP_SIDEBAR_ACTIVE_X_RANGE
        top = max(0, int(center_y - TP_SIDEBAR_ACTIVE_HALF_HEIGHT))
        bottom = min(int(screenshot.shape[0]), int(center_y + TP_SIDEBAR_ACTIVE_HALF_HEIGHT))
        left = max(0, int(x1))
        right = min(int(screenshot.shape[1]), int(x2))
        if bottom <= top or right <= left:
            return 0.0
        roi = screenshot[top:bottom, left:right]
        if roi.ndim != 3 or roi.shape[2] < 3:
            return 0.0
        b = roi[:, :, 0].astype(np.int16)
        g = roi[:, :, 1].astype(np.int16)
        r = roi[:, :, 2].astype(np.int16)
        cyan = (b > 170) & (g > 90) & (r < 80) & ((b - r) > 120)
        return float(cyan.mean())
    except Exception:
        return 0.0


def is_tp_sidebar_tab_selected(screenshot, tab_id: int) -> bool:
    """Check whether left-sidebar TP tab ``tab_id`` (1-based) is highlighted."""
    return _tp_sidebar_tab_cyan_fraction(screenshot, tab_id) >= TP_SIDEBAR_ACTIVE_MIN_CYAN_FRACTION


def get_active_tp_sidebar_tab(screenshot=None) -> Optional[int]:
    """Return the currently highlighted left-sidebar TP tab number (1-based)."""
    shot = screenshot if screenshot is not None else get_cached_screenshot(force_fresh=True)
    if shot is None:
        return None
    best_id = None
    best_fraction = 0.0
    for tab_id in range(1, len(TP_SIDEBAR_TAB_POSITIONS) + 1):
        fraction = _tp_sidebar_tab_cyan_fraction(shot, tab_id)
        if fraction >= TP_SIDEBAR_ACTIVE_MIN_CYAN_FRACTION and fraction > best_fraction:
            best_id = tab_id
            best_fraction = fraction
    return best_id


def _tp_header_identifier_changed(screenshot, reference) -> bool:
    """Return True when the TP header room-ID region differs from ``reference``."""
    if screenshot is None or reference is None:
        return False
    try:
        x1, y1, x2, y2 = TP_HEADER_ID_REGION
        current_roi = screenshot[y1:y2, x1:x2]
        reference_roi = reference[y1:y2, x1:x2]
        if current_roi.size == 0 or current_roi.shape != reference_roi.shape:
            return False
        diff = np.abs(
            current_roi.astype(np.int16) - reference_roi.astype(np.int16)
        )
        changed = int((diff.max(axis=2) > 20).sum())
        return changed >= TP_HEADER_ID_MIN_CHANGED_PIXELS
    except Exception:
        return False


def switch_tp_from_detail(tab_id: int, timeout: Optional[float] = None) -> bool:
    """Switch directly to another TP tab while already on a TP detail page.

    Returns False (without side effects beyond a failed tap/timeout) when the
    current screen is not a TP detail page or the tab index is unknown, so
    callers can fall back to the existing base-navigation path.
    """
    if tab_id < 1 or tab_id > len(TP_SIDEBAR_TAB_POSITIONS):
        return False
    screenshot = get_cached_screenshot()
    if screenshot is None:
        return False
    if not template_present(screenshot, "check-if-inside-tp"):
        return False
    if is_workers_section_open(screenshot):
        return False
    if is_tp_sidebar_tab_selected(screenshot, tab_id):
        return True

    x, y = TP_SIDEBAR_TAB_POSITIONS[tab_id - 1]
    reference_screenshot = screenshot
    if not adb_tap(x, y):
        return False

    switch_timeout = TP_DIRECT_SWITCH_TIMEOUT if timeout is None else timeout
    start = time.monotonic()

    def target_tab_active() -> bool:
        shot = get_cached_screenshot()
        return (
            shot is not None
            and template_present(shot, "check-if-inside-tp")
            and is_tp_sidebar_tab_selected(shot, tab_id)
            and _tp_header_identifier_changed(shot, reference_screenshot)
        )

    if not adaptive_wait("tp_direct_switch", target_tab_active, timeout=switch_timeout):
        return False

    # The header/tab highlight can update a frame or two before the TP detail
    # content finishes switching. Wait past that transition, then require a
    # fresh, readable timer so we never cache/return the old TP's timer.
    remaining = switch_timeout - (time.monotonic() - start)
    settle = max(0.0, min(TP_DIRECT_SWITCH_SETTLE, remaining))
    if settle > 0:
        time.sleep(settle)
    # Drop the cache built while polling the tab/header transition. It can still
    # contain the old TP's timer (and be within cache TTL after the settle).
    clear_screenshot_cache()

    def target_timer_ready() -> bool:
        shot = get_cached_screenshot()
        if shot is None:
            return False
        if not (
            template_present(shot, "check-if-inside-tp")
            and is_tp_sidebar_tab_selected(shot, tab_id)
            and _tp_header_identifier_changed(shot, reference_screenshot)
        ):
            return False
        return read_timer_digits_from_region(
            *TP_TIMER_SCAN_REGION, screenshot=shot
        ) is not None

    remaining = max(0.2, switch_timeout - (time.monotonic() - start))
    if not adaptive_wait("tp_direct_switch_timer", target_timer_ready, timeout=remaining):
        return False

    return True


def is_base_overview_open() -> bool:
    """Check if base overview menu is open (Trading post icons visible)."""
    screenshot = get_cached_screenshot()
    if screenshot is None:
        return False
    return template_present(screenshot, "trading-post-icon-small")


def describe_screen(screenshot=None) -> str:
    """Best-effort description of current screen (for logs/recovery)."""
    shot = screenshot if screenshot is not None else get_cached_screenshot()
    if shot is None:
        return "unknown"
    states = []
    if template_present(shot, "settings-icon"):
        states.append("home")
    if template_present(shot, "base-overview-icon"):
        states.append("base")
    if template_present(shot, "check-if-inside-tp"):
        states.append("inside_tp")
    if template_present(shot, "login-expired-prompt"):
        states.append("login_expired")
    if is_workers_section_open(shot):
        states.append("workers_open")
    return ",".join(states) if states else "unknown"


# ==============================================================================
# 2. Login & Session Management
# ==============================================================================

def is_login_expired() -> bool:
    """Check for login-expired-prompt in current screen."""
    screenshot = get_cached_screenshot()
    if screenshot is None:
        return False
    return template_present(screenshot, "login-expired-prompt")


def is_login_screen() -> bool:
    """Check if the game title/login screen is showing."""
    screenshot = get_cached_screenshot()
    if screenshot is None:
        return False
    return template_present(screenshot, "login-start-button")


def open_inbox() -> bool:
    """Opens inbox from home screen."""
    if not reach_home_screen():
        return False

    success = tap_coord("home_inbox_icon")
    if not success:
        success, _ = click_template(
            "home-screen-inbox-icon",
            timing_key="inbox_open_click",
            wait_after=False,
        )

    static_wait("server_check_delay")
    return success


def perform_login() -> bool:
    """
    Universal login handler.
    Supports both:
    1. Re-login (Session Expired popup -> Confirm -> Start)
    2. Fresh Login (Title Screen -> Start)
    """
    logger.info("Performing login sequence...")

    if is_login_expired():
        click_template(
            "login-expired-prompt-confirmation",
            timing_key="error_confirm_click",
            max_retries=1,
        )

    if not click_template("login-start-button", timing_key="login_start_click")[0]:
        logger.error("Failed to find Login Start button. Cannot proceed.")
        return False

    logger.info("Waiting for home screen...")
    if adaptive_wait("login_sequence", is_home_screen, timeout=60):
        logger.info("Login successful")
        return True

    logger.error("Login timeout - Home screen never appeared.")
    return False


def validate_login_session() -> bool:
    """
    Orchestrator: Checks session, relogins if needed, cleans up UI.
    """
    logger.debug("Validating login session...")

    # Fast path: popup or title screen already visible on the current screen
    if is_login_expired() or is_login_screen():
        return perform_login()

    if not open_inbox():
        if is_login_expired() or is_login_screen():
            return perform_login()
        logger.error("Could not reach home screen to validate session")
        return False

    if is_login_expired():
        return perform_login()

    logger.debug("Session is valid. Closing inbox.")
    success = tap_coord("inbox_back_button")
    if not success:
        success, _ = click_template(
            "back-icon-2", description="close_inbox", wait_after=False, max_retries=0
        )
    if success:
        static_wait("post_click_wait")
    return success


# ==============================================================================
# 3. Core Navigation
# ==============================================================================

def _known_screen_state() -> Optional[str]:
    """Best-effort interactive screen classification for home navigation."""
    screenshot = get_cached_screenshot()
    if screenshot is None:
        return None
    if template_present(screenshot, "settings-icon"):
        return "home"
    if is_workers_section_open(screenshot):
        return "workers"
    if template_present(screenshot, "check-if-inside-tp") or template_present(
        screenshot, "tp-entry-arrow", threshold=0.85
    ):
        return "inside_tp"
    if template_present(screenshot, "base-overview-icon"):
        return "base"
    return None


def reach_home_screen(max_attempts: int = 15, timeout: float = 45.0) -> bool:
    logger.debug("Navigating to home screen")

    # An open operator panel doesn't respond to the back arrow; close it first
    if is_workers_section_open():
        adb_back_key()
        wait_until(
            lambda: _known_screen_state() != "workers",
            timeout=3.0,
            description="worker panel close",
        )

    deadline = time.monotonic() + timeout
    attempts = 0
    last_action_time = 0.0

    while time.monotonic() < deadline and attempts < max_attempts:
        state = _known_screen_state()
        if state == "home":
            return True

        if state is None:
            # Loading/transition frames (or an unknown popup). Wait for a
            # usable screen instead of treating slow loading as a failure;
            # keep a slow fallback back-tap for unexpected menus/dialogs.
            now = time.monotonic()
            if now - last_action_time >= 4.0:
                tap_coord("back_button")
                attempts += 1
                last_action_time = now
            time.sleep(0.1)
            continue

        if state == "workers":
            adb_back_key()
            attempts += 1
            last_action_time = time.monotonic()
            while time.monotonic() < deadline:
                if _known_screen_state() != "workers":
                    break
                time.sleep(0.1)
            continue

        success = tap_coord("back_button")
        if not success:
            success, _ = click_template(
                "back-icon",
                wait_after=False,
                description="reach_home:back",
                timing_key="nav_back_click",
                max_retries=0,
                learn=False,
            )
        attempts += 1
        tap_time = time.monotonic()
        last_action_time = tap_time
        if not success:
            static_wait("retry_delay")
            continue

        # Wait out the transition/loading screen instead of tapping back
        # repeatedly while the game is still loading. If the same screen
        # persists for 2.5s, the tap was likely ignored and we retry.
        while time.monotonic() < deadline:
            new_state = _known_screen_state()
            if new_state == "home":
                return True
            if new_state is not None and new_state != state:
                break
            if new_state == state and time.monotonic() - tap_time >= 2.5:
                break
            time.sleep(0.1)

    logger.warning(f"Failed to reach home screen after {attempts} attempts")
    return False


def reach_base(max_back_attempts: int = 15) -> bool:
    logger.debug("Navigating to base")

    for _ in range(max_back_attempts):
        screenshot = get_cached_screenshot()
        if screenshot is None:
            static_wait("retry_delay")
            continue

        if template_present(screenshot, "base-overview-icon"):
            return True

        if template_present(screenshot, "settings-icon"):
            logger.debug("Reached home screen, navigating to base")
            success = tap_coord("base_icon")
            if not success:
                success, _ = click_template(
                    "base-icon",
                    description="reach_base:base_icon",
                    wait_after=False,
                    max_retries=0,
                )

            if success and adaptive_wait("base_transition", is_base, timeout=15):
                return True
            continue

        success = tap_coord("back_button")
        if not success:
            success, _ = click_template(
                "back-icon",
                wait_after=False,
                description="reach_base:back",
                max_retries=0,
            )

        if success:
            static_wait("screen_transition")
        else:
            static_wait("retry_delay")

    logger.warning("Failed to navigate to base")
    return False


def reach_base_left_side() -> bool:
    if not reach_base():
        return False

    # Check for zoomed out view
    screenshot = get_cached_screenshot()
    if screenshot is not None:
        zoomed_out = find_best_match(screenshot, "trading-post-zoomed-out-base")
        if zoomed_out:
            logger.debug("Base appears zoomed out, repositioning")
            if not adb_tap(zoomed_out["x"], zoomed_out["y"]):
                logger.error("Failed to tap zoomed-out base; aborting reposition")
                return False
            static_wait("post_click_wait")
            if not reach_base():
                return False

    if not swipe_right():
        logger.error("Failed to swipe base to left side")
        return False
    if not swipe_right():
        logger.error("Failed to swipe base to left side")
        return False
    static_wait("base_left_side_position")
    return True


def enter_base_overview() -> bool:
    if not reach_base():
        return False

    success, _ = click_template("base-overview-icon", threshold=0.8, wait_after=False)

    if success:
        if adaptive_wait("base_overview_load", is_base_overview_open):
            return True
    return False


def ensure_at_location(
    check_func: Callable[[], bool],
    navigate_func: Callable[[], bool],
    location: str = "target location",
) -> bool:
    if check_func():
        return True

    logger.info(f"Navigating to {location}...")
    success = navigate_func()
    if success:
        static_wait("post_navigation")
    return success


# ==============================================================================
# 4. Vision & Interaction
# ==============================================================================

def find_trading_posts() -> List[Dict]:
    logger.debug("Searching for trading posts")

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        screenshot = get_cached_screenshot(force_fresh=True)
        if screenshot is not None:
            matches = find_template_in_image(screenshot, "trading-post")
            if matches:
                matches.sort(key=lambda m: m["x"])
                logger.debug(f"Found {len(matches)} trading post(s)")
                return matches
        time.sleep(0.25)

    logger.warning("No trading posts found within timeout")
    return []


def find_factories() -> List[Dict]:
    logger.debug("Searching for factories")

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        screenshot = get_cached_screenshot(force_fresh=True)
        if screenshot is not None:
            matches = find_template_in_image(screenshot, "factory")
            if matches:
                matches.sort(key=lambda m: m["x"])
                logger.debug(f"Found {len(matches)} factory(ies)")
                return matches
        time.sleep(0.25)

    logger.warning("No factories found within timeout")
    return []


def find_and_click_text(
    text: str,
    confidence_threshold: float = 0.6,
    max_retries: int = None,
) -> Tuple[bool, int]:
    if max_retries is None:
        max_retries = wait_optimizer.action_max_retries

    for retry_count in range(max_retries + 1):
        wait_time = wait_optimizer.get_wait_time("text_find")
        time.sleep(wait_time)

        coords = find_text_coordinates(text, confidence_threshold)

        success = False
        if coords:
            success = adb_tap(coords[0][0], coords[0][1])

        should_retry, next_wait = wait_optimizer.record_wait_result(
            "text_find", wait_time, success, retry_count
        )

        if success:
            static_wait("post_click_wait")
            return True, retry_count

        if not should_retry or retry_count >= max_retries:
            break

        extra_wait = next_wait - wait_time
        if extra_wait > 0:
            time.sleep(extra_wait)

    return False, max_retries


def wait_for_template(
    template_name: str,
    timeout: int = 40,
    threshold: float = 0.8,
    check_interval: float = 0.05,
    region: Optional[Tuple[int, int, int, int]] = None,
    post_wait: bool = True,
) -> Optional[Dict]:
    logger.debug(f"Waiting for '{template_name}' (timeout: {timeout}s)")

    start_time = time.monotonic()

    while time.monotonic() - start_time < timeout:
        screenshot = get_cached_screenshot(force_fresh=True)
        if screenshot is not None:
            match = find_best_match(screenshot, template_name, threshold, region)
            if match:
                if post_wait:
                    static_wait("post_template_find")
                return match
        time.sleep(check_interval)

    logger.warning(f"Template '{template_name}' not found after {timeout}s")
    return None


# ==============================================================================
# 5. Utilities
# ==============================================================================

def retry_operation(
    func: Callable[[], bool],
    max_attempts: int = 3,
    delay_type: str = "retry_delay",
    desc: str = "operation",
) -> bool:
    for attempt in range(1, max_attempts + 1):
        if func():
            return True
        if attempt < max_attempts:
            static_wait(delay_type)
    return False
