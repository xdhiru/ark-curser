"""
ADB operations for Android device control with in-memory screenshot caching.
"""

import subprocess
import time
import gzip
import cv2
import numpy as np
from typing import Optional, List, Tuple, Union
from utils.config_loader import get_config_value
from utils.logger import logger
from utils.adaptive_waits import wait_optimizer

# Configuration
ADB_PATH = get_config_value("adb_path", "adb")
DEVICE_IP = get_config_value("device_ip", "127.0.0.1:5555")
TARGET_WIDTH = 1920
TARGET_HEIGHT = 1080

# Cache State
_current_screenshot = None
_last_screenshot_time = 0.0
_SCREENSHOT_CACHE_DURATION = float(get_config_value("screenshot_cache_seconds", 0.5))
_COMMAND_TIMEOUT = float(get_config_value("adb_command_timeout", 20))
# "auto" benchmarks png vs raw gzip (screencap | gzip -1) once and picks the fastest.
_SCREENCAP_METHOD = str(get_config_value("screencap_method", "auto")).lower()


def adb_run_checked(
    cmd: List[str], capture_output: bool = True
) -> Tuple[bool, Union[str, bytes]]:
    """Run an ADB command and return (success, output).

    Input helpers must check the boolean: a timed-out/failed tap or swipe did
    not reach the device, and reporting it as success defeats template-click
    fallbacks and closed-loop retries.
    """
    try:
        if capture_output:
            result = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
                timeout=_COMMAND_TIMEOUT,
            )
            return True, result.stdout
        subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=_COMMAND_TIMEOUT,
        )
        return True, ""
    except subprocess.TimeoutExpired:
        logger.error(f"ADB command timed out: {' '.join(cmd)}")
    except subprocess.CalledProcessError as e:
        logger.error(f"ADB failed: {' '.join(cmd)} | Error: {e.stderr}")
    except Exception as e:
        logger.error(f"ADB error: {' '.join(cmd)} | Error: {e}")
    return False, b"" if capture_output else ""


def adb_run(cmd: List[str], capture_output: bool = True) -> Union[str, bytes]:
    """Run an ADB command, returning output (empty on failure)."""
    return adb_run_checked(cmd, capture_output)[1]


def _validate_frame_resolution(image: np.ndarray) -> bool:
    height, width = image.shape[:2]
    if width != TARGET_WIDTH or height != TARGET_HEIGHT:
        logger.error(
            f"Unexpected emulator resolution {width}x{height}; expected "
            f"{TARGET_WIDTH}x{TARGET_HEIGHT}. Coordinates/templates are tied to 1920x1080."
        )
        return False
    return True


def _decode_png(data: bytes) -> Optional[np.ndarray]:
    if not data:
        return None
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None or not image.size:
        return None
    return image if _validate_frame_resolution(image) else None


def _decode_raw_screencap(data: bytes) -> Optional[np.ndarray]:
    """Decode Android raw screencap bytes (width, height, format, [colorspace], RGBA pixels)."""
    if len(data) < 12:
        return None
    width = int.from_bytes(data[0:4], "little")
    height = int.from_bytes(data[4:8], "little")
    if width <= 0 or height <= 0 or width > 10000 or height > 10000:
        return None
    pixel_bytes = width * height * 4
    header_size = len(data) - pixel_bytes
    if header_size not in (12, 16):
        logger.error(
            f"Unexpected raw screencap size/header: {len(data)} bytes for "
            f"{width}x{height} (header={header_size})"
        )
        return None
    if width != TARGET_WIDTH or height != TARGET_HEIGHT:
        logger.error(
            f"Unexpected emulator resolution {width}x{height}; expected "
            f"{TARGET_WIDTH}x{TARGET_HEIGHT}. Coordinates/templates are tied to 1920x1080."
        )
        return None
    rgba = np.frombuffer(data, dtype=np.uint8, count=pixel_bytes, offset=header_size).reshape(
        (height, width, 4)
    )
    return cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR)


def _capture_png() -> Optional[np.ndarray]:
    try:
        result = subprocess.run(
            [ADB_PATH, "-s", DEVICE_IP, "exec-out", "screencap", "-p"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
            timeout=_COMMAND_TIMEOUT,
        )
        return _decode_png(result.stdout)
    except subprocess.TimeoutExpired:
        logger.error("PNG screenshot capture timed out")
    except Exception as e:
        logger.error(f"PNG screenshot failed: {e}")
    return None


def _capture_raw_gzip() -> Optional[np.ndarray]:
    try:
        result = subprocess.run(
            [ADB_PATH, "-s", DEVICE_IP, "exec-out", "screencap | gzip -1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
            timeout=_COMMAND_TIMEOUT,
        )
        if not result.stdout:
            return None
        raw = gzip.decompress(result.stdout)
        return _decode_raw_screencap(raw)
    except subprocess.TimeoutExpired:
        logger.error("Raw gzip screenshot capture timed out")
    except Exception as e:
        logger.error(f"Raw gzip screenshot failed: {e}")
    return None


def _capture_by_method(method: str) -> Optional[np.ndarray]:
    if method == "raw_gzip":
        return _capture_raw_gzip()
    return _capture_png()


def _capture_screen() -> Optional[np.ndarray]:
    """Capture a screenshot using the fastest available screencap method."""
    global _SCREENCAP_METHOD

    if _SCREENCAP_METHOD == "auto":
        best_image = None
        best_method = None
        best_cost = float("inf")
        for method in ("raw_gzip", "png"):
            started = time.monotonic()
            image = _capture_by_method(method)
            cost = time.monotonic() - started
            if image is not None and cost < best_cost:
                best_cost = cost
                best_image = image
                best_method = method
        if best_method is not None:
            _SCREENCAP_METHOD = best_method
            logger.info(f"Screencap method selected: {best_method} ({best_cost * 1000:.0f}ms)")
            return best_image
        logger.error("All screencap methods failed")
        return None

    if _SCREENCAP_METHOD not in ("png", "raw_gzip"):
        logger.warning(f"Unknown screencap_method '{_SCREENCAP_METHOD}', using png")
        _SCREENCAP_METHOD = "png"

    image = _capture_by_method(_SCREENCAP_METHOD)
    if image is None and _SCREENCAP_METHOD != "png":
        logger.warning(f"Screencap method '{_SCREENCAP_METHOD}' failed; falling back to png")
        _SCREENCAP_METHOD = "png"
        image = _capture_png()
    return image


def get_cached_screenshot(force_fresh: bool = False) -> Optional[np.ndarray]:
    """Get screenshot with short-lived caching."""
    global _current_screenshot, _last_screenshot_time

    now = time.monotonic()

    if (
        not force_fresh
        and _current_screenshot is not None
        and (now - _last_screenshot_time) < _SCREENSHOT_CACHE_DURATION
    ):
        return _current_screenshot

    image = _capture_screen()
    if image is not None:
        _current_screenshot = image
        # Timestamp after capture: a capture takes ~200ms, longer than the cache TTL,
        # so stamping before capture would make the cache never hit.
        _last_screenshot_time = time.monotonic()
        return image

    return None


def clear_screenshot_cache():
    global _current_screenshot, _last_screenshot_time
    _current_screenshot = None
    _last_screenshot_time = 0.0


def adb_connect(device_ip: Optional[str] = None) -> str:
    target = device_ip or DEVICE_IP
    ok, output = adb_run_checked([ADB_PATH, "connect", target])
    if not ok:
        return ""
    if isinstance(output, bytes):
        return output.decode("utf-8", errors="replace").strip()
    return str(output).strip()


def adb_is_device_ready() -> bool:
    ok, output = adb_run_checked([ADB_PATH, "devices"])
    if not ok:
        return False
    if isinstance(output, bytes):
        text = output.decode("utf-8", errors="replace")
    else:
        text = str(output)
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == DEVICE_IP and parts[1] == "device":
            return True
    return False


def adb_tap(x, y: Optional[int] = None) -> bool:
    """Tap coordinates and clear screenshot cache."""
    if y is None:
        if isinstance(x, dict):
            x, y = x["x"], x["y"]
        elif isinstance(x, (list, tuple)):
            first = x[0]
            if isinstance(first, dict):
                x, y = first["x"], first["y"]
            else:
                x, y = first, x[1]
        else:
            raise ValueError(f"Invalid tap coordinates: {x}")

    x, y = int(x), int(y)
    logger.debug(f"Tap: ({x}, {y})")
    ok, _ = adb_run_checked(
        [ADB_PATH, "-s", DEVICE_IP, "shell", "input", "tap", str(x), str(y)],
        capture_output=False,
    )
    clear_screenshot_cache()
    return ok


def adb_swipe(x1, y1, x2, y2, duration=300) -> bool:
    ok, _ = adb_run_checked(
        [
            ADB_PATH, "-s", DEVICE_IP, "shell", "input", "swipe",
            str(x1), str(y1), str(x2), str(y2), str(duration),
        ],
        capture_output=False,
    )
    clear_screenshot_cache()
    return ok


def adb_back_key() -> bool:
    """Send Android BACK key (closes panels/dialogs)."""
    logger.debug("Pressing BACK key")
    ok, _ = adb_run_checked(
        [ADB_PATH, "-s", DEVICE_IP, "shell", "input", "keyevent", "4"],
        capture_output=False,
    )
    clear_screenshot_cache()
    return ok


# --- Optimized Swipes ---
def swipe_left() -> bool:
    logger.debug("Swiping left")
    ok = adb_swipe(1650, 535, 700, 535)
    if not ok:
        logger.warning("Left swipe ADB command failed")
    wait_optimizer.static_wait("swipe_completion")
    return ok


def swipe_right() -> bool:
    logger.debug("Swiping right")
    ok = adb_swipe(700, 535, 1650, 535)
    if not ok:
        logger.warning("Right swipe ADB command failed")
    wait_optimizer.static_wait("swipe_completion")
    return ok


def slow_swipe_left() -> bool:
    logger.debug("Slow swipe left")
    ok = adb_swipe(1500, 550, 1000, 550, 700)
    if not ok:
        logger.warning("Slow left swipe ADB command failed")
    wait_optimizer.static_wait("slow_swipe_completion")
    return ok
