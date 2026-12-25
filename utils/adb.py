"""
ADB operations for Android device control with in-memory screenshot caching.
"""

import subprocess
import time
import cv2
import numpy as np
from typing import Optional, List, Tuple, Union
from utils.config_loader import get_config_value
from utils.logger import logger
from utils.adaptive_waits import wait_optimizer

# Configuration
ADB_PATH = get_config_value("adb_path", "adb")
DEVICE_IP = get_config_value("device_ip", "127.0.0.1:5555")

# Cache State
_current_screenshot = None
_last_screenshot_time = 0.0
_SCREENSHOT_CACHE_DURATION = float(get_config_value("screenshot_cache_seconds", 0.2))
_COMMAND_TIMEOUT = float(get_config_value("adb_command_timeout", 20))


def adb_run(cmd: List[str], capture_output: bool = True) -> Union[str, bytes]:
    """Run an ADB command."""
    try:
        if capture_output:
            result = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
                timeout=_COMMAND_TIMEOUT,
            )
            return result.stdout
        else:
            subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=_COMMAND_TIMEOUT,
            )
            return ""
    except subprocess.TimeoutExpired:
        logger.error(f"ADB command timed out: {' '.join(cmd)}")
        return b"" if capture_output else ""
    except subprocess.CalledProcessError as e:
        logger.error(f"ADB failed: {' '.join(cmd)} | Error: {e.stderr}")
        return b"" if capture_output else ""
    except Exception as e:
        logger.error(f"ADB error: {' '.join(cmd)} | Error: {e}")
        return b"" if capture_output else ""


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

    # Capture new
    try:
        result = subprocess.run(
            [ADB_PATH, "-s", DEVICE_IP, "exec-out", "screencap", "-p"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
            timeout=_COMMAND_TIMEOUT,
        )
        image = cv2.imdecode(np.frombuffer(result.stdout, dtype=np.uint8), cv2.IMREAD_COLOR)

        if image is not None:
            _current_screenshot = image
            _last_screenshot_time = now
            return image

    except subprocess.TimeoutExpired:
        logger.error("Screenshot capture timed out")
    except Exception as e:
        logger.error(f"Screenshot failed: {e}")

    return None


def clear_screenshot_cache():
    global _current_screenshot, _last_screenshot_time
    _current_screenshot = None
    _last_screenshot_time = 0.0


def adb_connect(device_ip: Optional[str] = None) -> str:
    target = device_ip or DEVICE_IP
    return adb_run([ADB_PATH, "connect", target], capture_output=False)


def adb_is_device_ready() -> bool:
    output = adb_run([ADB_PATH, "devices"])
    return b"device\n" in output or b"device\r\n" in output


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
    adb_run([ADB_PATH, "-s", DEVICE_IP, "shell", "input", "tap", str(x), str(y)], capture_output=False)
    clear_screenshot_cache()
    return True


def adb_swipe(x1, y1, x2, y2, duration=300):
    adb_run(
        [
            ADB_PATH, "-s", DEVICE_IP, "shell", "input", "swipe",
            str(x1), str(y1), str(x2), str(y2), str(duration),
        ],
        capture_output=False,
    )
    clear_screenshot_cache()


def adb_back_key():
    """Send Android BACK key (closes panels/dialogs)."""
    logger.debug("Pressing BACK key")
    adb_run(
        [ADB_PATH, "-s", DEVICE_IP, "shell", "input", "keyevent", "4"],
        capture_output=False,
    )
    clear_screenshot_cache()


# --- Optimized Swipes ---
def swipe_left():
    logger.debug("Swiping left")
    adb_swipe(1650, 535, 700, 535)
    wait_optimizer.static_wait("swipe_completion")


def swipe_right():
    logger.debug("Swiping right")
    adb_swipe(700, 535, 1650, 535)
    wait_optimizer.static_wait("swipe_completion")


def slow_swipe_left():
    logger.debug("Slow swipe left")
    adb_swipe(1500, 550, 1000, 550, 700)
    wait_optimizer.static_wait("slow_swipe_completion")
