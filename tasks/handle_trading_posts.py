"""
Trading post management with curse/uncurse scheduling.
"""

import logging
import heapq
import json
import os
import time
from contextlib import contextmanager
from collections import OrderedDict
from pathlib import Path
from typing import List, Tuple, Optional, Iterable, Dict, Set

import numpy as np

from tasks.navigation import (
    reach_base,
    reach_base_left_side,
    is_inside_tp,
    is_workers_section_open,
    find_trading_posts,
    validate_login_session,
    perform_login,
    is_login_expired,
    tap_coord,
    describe_screen,
    switch_tp_from_detail,
    get_active_tp_sidebar_tab,
)
from tasks.factory_collection import collect_factory_products
from utils.ocr import read_timer_from_region
from utils.adb import adb_tap, adb_back_key, get_cached_screenshot, slow_swipe_left
from utils.logger import logger
from utils.time_helper import get_ist_time_and_remaining
from utils.vision import (
    find_best_match,
    find_templates_in_region,
    template_present,
)
from utils.click_helper import (
    click_template,
    click_region,
    static_wait,
    adaptive_wait,
    wait_until,
)
from utils.config_loader import get_config_value

SCREEN_COORDS = get_config_value('screen_coordinates', {})
TESTING = get_config_value('currently_testing', False)

CURSE_EXECUTION_BUFFER = 2 if TESTING else float(get_config_value('curse_execution_buffer', 60))
CURSE_CONFLICT_THRESHOLD = float(get_config_value('curse_conflict_threshold', 240))
CURSE_PRELAY = float(get_config_value('curse_prelay', 40))
CURSE_PREP_LEAD = float(get_config_value('curse_prep_lead', 25))
UNCURSE_DELAY = float(get_config_value('uncurse_delay', 10))
CURSE_CLUSTER_WINDOW = max(CURSE_CONFLICT_THRESHOLD, CURSE_PRELAY + UNCURSE_DELAY + 30.0)
STAY_INSIDE_TP = bool(get_config_value('stay_inside_tp', True))
DIRECT_TP_SWITCH = bool(get_config_value('direct_tp_switch', True))
FACTORY_COLLECTION_ENABLED = bool(get_config_value('factory_collection.enabled', True))
FACTORY_COLLECTION_COOLDOWN = float(
    get_config_value('factory_collection.cooldown_seconds', 14400)
)
WORKER_SEARCH_MAX_SWIPES = int(get_config_value('worker_search_max_swipes', 6))
WORKER_STATE_SAVE_FILE = get_config_value(
    'worker_state.save_file', 'config/saved_productivity_workers.json'
)
WORKER_CONFIRM_TIMEOUT = float(get_config_value('worker_confirmation_timeout', 20))
WORKER_CONFIRM_RETAP_INTERVAL = float(get_config_value('worker_confirmation_retap_interval', 2.0))
WORKER_DESELECT_TIMEOUT = float(get_config_value('worker_deselect_timeout', 4))
WORKER_DESELECT_RETAP_INTERVAL = float(get_config_value('worker_deselect_retap_interval', 0.8))
WORKER_SELECTION_TIMEOUT = float(get_config_value('worker_selection_timeout', 1.5))
WORKER_SELECTION_MAX_ATTEMPTS = int(get_config_value('worker_selection_max_attempts', 3))
WORKER_GRID_REGION = tuple(SCREEN_COORDS.get('worker_grid_region', [590, 230, 1830, 1040]))
WORKER_CARD_GRID_REGION = tuple(
    SCREEN_COORDS.get('worker_selection_grid_region', [590, 105, 1830, 965])
)
WORKER_CARD_BORDER_ROWS = tuple(
    SCREEN_COORDS.get('worker_selection_border_rows', [531, 952])
)
WORKER_CARD_BORDER_TOLERANCE = int(
    SCREEN_COORDS.get('worker_selection_border_tolerance', 8)
)
WORKER_TEMPLATE_MIN_MARGIN = float(get_config_value('worker_template_min_margin', 0.03))
if TESTING:
    logger.warning(
        "currently_testing is enabled: CURSE_EXECUTION_BUFFER shortened to 2s; "
        "do not use for production runs"
    )


def _worker_selection_border_mask(image: np.ndarray) -> np.ndarray:
    """Boolean mask for the cyan border shown around selected worker cards."""
    if image is None or image.ndim < 3:
        return np.zeros((0, 0), dtype=bool)
    b = image[..., 0].astype(np.int16)
    g = image[..., 1].astype(np.int16)
    r = image[..., 2].astype(np.int16)
    return (b > 170) & (g > 90) & (r < 80) & ((b - r) > 120)


def _has_horizontal_run(mask: np.ndarray, min_length: int) -> bool:
    """True if any row of `mask` has at least `min_length` contiguous True pixels."""
    if mask.size == 0 or mask.shape[-1] < min_length:
        return False
    if mask.ndim == 1:
        mask = mask[None, :]
    for row in mask:
        if int(row.sum()) < min_length:
            continue
        prefix = np.concatenate(([0], np.cumsum(row, dtype=np.int32)))
        if bool(np.any((prefix[min_length:] - prefix[:-min_length]) >= min_length)):
            return True
    return False


def is_worker_card_selected(screenshot: Optional[np.ndarray], match: Dict) -> bool:
    """Check whether the worker card at `match` currently shows a selection border."""
    if screenshot is None:
        return False
    rows = WORKER_CARD_BORDER_ROWS
    if not rows:
        return False
    mx, my = int(match["x"]), int(match["y"])
    border_y = min(rows, key=lambda v: abs(int(v) - my))
    if abs(border_y - my) > 80:
        return False
    y1 = max(0, border_y - WORKER_CARD_BORDER_TOLERANCE)
    y2 = min(screenshot.shape[0], border_y + WORKER_CARD_BORDER_TOLERANCE + 1)
    x1 = max(0, mx - 80)
    x2 = min(screenshot.shape[1], mx + 80)
    if x2 - x1 < 80:
        x1 = max(0, min(screenshot.shape[1] - 80, mx - 40))
        x2 = min(screenshot.shape[1], x1 + 80)
    mask = _worker_selection_border_mask(screenshot[y1:y2, x1:x2])
    return _has_horizontal_run(mask, 60)


def any_worker_card_selected(screenshot: Optional[np.ndarray]) -> bool:
    """True if any visible worker card in the grid is currently selected."""
    if screenshot is None:
        return False
    x1, y1, x2, y2 = WORKER_CARD_GRID_REGION
    x1, y1 = max(0, int(x1)), max(0, int(y1))
    x2, y2 = min(screenshot.shape[1], int(x2)), min(screenshot.shape[0], int(y2))
    if x2 <= x1 or y2 <= y1:
        return False
    mask = _worker_selection_border_mask(screenshot[y1:y2, x1:x2])
    return _has_horizontal_run(mask, 80)


class WorkerConfig:
    WORKERS = {
        'Proviso': ('supporter', 'char-name-proviso'),
        'Quartz': ('guard', 'char-name-quartz'),
        'Tequila': ('guard', 'char-name-tequila'),
        'Pozemka': ('sniper', 'char-name-pozemka'),
        'Tuye': ('medic', 'char-name-tuye'),
        'Jaye': ('specialist', 'char-name-jaye'),
        'MrNothing': ('specialist', 'char-name-mrnothing'),
        'Shamare': ('supporter', 'char-name-shamare'),
        'Firewhistle': ('defender', 'char-name-firewhistle'),
        'Kirara': ('specialist', 'char-name-kirara'),
        'Gummy': ('defender', 'char-name-gummy'),
        'Midnight': ('guard', 'char-name-midnight'),
        'Texas': ('vanguard', 'char-name-texas'),
        'Lappland': ('guard', 'char-name-lappland'),
        'Exusiai': ('sniper', 'char-name-exusiai'),
        'Lemuen': ('sniper', 'char-name-lemuen'),
        'Underflow': ('defender', 'char-name-underflow'),
        'Andreana': ('sniper', 'char-name-andreana'),
        'Gladiia': ('specialist', 'char-name-gladiia'),
        'Skadi': ('guard', 'char-name-skadi'),
        'Specter': ('guard', 'char-name-specter'),
        'Ulpianus': ('guard', 'char-name-ulpianus'),
        'Rosmontis': ('sniper', 'char-name-rosmontis'),
        'Ebenholz': ('caster', 'char-name-ebenholz'),
    }
    CURSE_WORKERS = ('Proviso', 'Quartz', 'Tequila')

    # Precomputed lookup tables
    TEMPLATE_TO_NAME = {tpl: name for name, (_, tpl) in WORKERS.items()}
    TEMPLATE_NAMES = tuple(tpl for _, tpl in WORKERS.values())
    KNOWN_NAMES = tuple(WORKERS.keys())


def _saved_worker_state_path() -> Optional[Path]:
    # Unit tests must never read/write the live runtime worker state file.
    if os.environ.get("ARK_CURSER_TEST_MODE"):
        return None
    path = Path(WORKER_STATE_SAVE_FILE)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    return path


def _valid_productivity_worker_list(workers) -> bool:
    return (
        isinstance(workers, (list, tuple))
        and len(workers) == 3
        and len(set(workers)) == 3
        and all(name in WorkerConfig.WORKERS for name in workers)
        and set(workers) != set(WorkerConfig.CURSE_WORKERS)
    )


def _load_saved_productivity_workers() -> Dict[int, List[str]]:
    path = _saved_worker_state_path()
    if path is None or not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"Failed to load saved worker state from {path}: {e}")
        return {}
    if not isinstance(raw, dict):
        return {}
    saved: Dict[int, List[str]] = {}
    for key, workers in raw.items():
        try:
            tp_id = int(key)
        except (TypeError, ValueError):
            continue
        if tp_id > 0 and _valid_productivity_worker_list(workers):
            saved[tp_id] = list(workers)
    return saved


def _remember_productivity_workers(tp_id, workers) -> None:
    if not isinstance(tp_id, int):
        return
    if not _valid_productivity_worker_list(workers):
        return
    path = _saved_worker_state_path()
    if path is None:
        return
    try:
        saved = _load_saved_productivity_workers()
        saved[tp_id] = list(workers)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(
                {str(k): saved[k] for k in sorted(saved)},
                indent=2,
            ),
            encoding="utf-8",
        )
        os.replace(tmp_path, path)
    except Exception as e:
        logger.warning(f"Failed to save productivity workers for TP {tp_id}: {e}")


def _known_productivity_workers_snapshot() -> Dict[int, List[str]]:
    """Merge persisted productivity workers with current in-memory TP state."""
    known = _load_saved_productivity_workers()
    for tp in list(getattr(TradingPost, "_instances", [])):
        tp_id = getattr(tp, "id", None)
        workers = getattr(tp, "productivity_workers", None)
        if isinstance(tp_id, int) and _valid_productivity_worker_list(workers):
            known[tp_id] = list(workers)
    return known


class TradingPostAdapter(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        return f"[TP {self.extra['tp_id']}] {msg}", kwargs


class TradingPost:
    _instances = []
    _curse_uncurse_queue = []
    _seq_counter = 0
    _stationed_tp_id = None
    _last_validation_time = 0.0
    _last_action_time = 0.0
    _last_factory_collection_time = 0.0

    def __init__(
        self,
        x: int,
        y: int,
        tp_id: Optional[int] = None,
        previous_workers_by_tp: Optional[Dict[int, List[str]]] = None,
    ):
        self.x = x
        self.y = y
        self.id = tp_id
        self.productivity_workers = []
        self.execution_time = 0.0
        self.is_cursed = False
        self._curse_workers_confirmed = False
        self._curse_workers_saved = False
        self._curse_prepared = False
        self._previous_workers_by_tp = dict(previous_workers_by_tp or {})

        self.logger = TradingPostAdapter(logger, {'tp_id': tp_id if tp_id is not None else '?'})

        self._instances.append(self)
        self._initialize()

    def _set_id(self, tp_id: int):
        self.id = tp_id
        self.logger.extra['tp_id'] = tp_id

    def _initialize(self):
        self.logger.debug("Initializing")
        max_attempts = 3
        for attempt in range(max_attempts):
            if self._update_execution_time():
                guard = self._guard_curse_workers_after_rescan()
                if guard == "ok":
                    self._schedule_curse()
                    return
                if guard == "restored":
                    if self._update_execution_time():
                        self._schedule_curse()
                        return
                # Do not let a stale timer survive a failed worker guard or
                # post-restore timer read; the retry must re-initialize.
                self.execution_time = 0.0
            if attempt + 1 < max_attempts:
                self.logger.warning(
                    f"Timer/worker recovery failed during initialization (attempt {attempt + 1}/{max_attempts}); retrying"
                )
                static_wait("retry_delay")
        self.logger.error(
            "Failed to read timer or verify/restore workers during initialization; scheduling retry"
        )
        self._schedule_retry(True, delay=15)

    # --- Navigation ---
    def _is_inside_this_tp(self) -> bool:
        return TradingPost._stationed_tp_id == self.id and (
            is_inside_tp() or is_workers_section_open()
        )

    def ensure_inside(self) -> bool:
        with self._ensure_inside_tp() as ready:
            return ready

    @contextmanager
    def _ensure_inside_tp(self):
        if self._is_inside_this_tp():
            yield True
            return

        # Operator panel doesn't respond to the back arrow; close it first
        if is_workers_section_open():
            self._cancel_worker_section()

        # Shortcut: when already on another TP detail page, switch via the left
        # sidebar 01/02/03 tab instead of going back to base and re-entering.
        if self.id is not None and DIRECT_TP_SWITCH and switch_tp_from_detail(self.id):
            TradingPost._stationed_tp_id = self.id
            self.logger.info(f"Switched directly to TP {self.id} via sidebar tab")
            yield True
            return

        if not reach_base_left_side():
            self.logger.error(f"Failed to navigate to base. Screen: {describe_screen()}")
            yield False
            return

        for _ in range(3):
            if self._enter_trading_post():
                if adaptive_wait("tp_interior_load", is_inside_tp, timeout=10):
                    if self.id is None:
                        actual_id = get_active_tp_sidebar_tab()
                        if actual_id is None:
                            self.logger.error(
                                "Entered a trading post but could not identify its sidebar tab number"
                            )
                            TradingPost._stationed_tp_id = None
                            yield False
                            return
                        self._set_id(actual_id)
                        self.logger.info(f"Detected TP {actual_id} from sidebar tab")
                    TradingPost._stationed_tp_id = self.id
                    yield True
                    return
                logger.debug("Inside template did not appear after entering, retrying entry")

        TradingPost._stationed_tp_id = None
        self.logger.error(f"Failed to confirm entry. Screen: {describe_screen()}")
        yield False

    def _enter_trading_post(self) -> bool:
        """
        Robust entry logic. Handles two cases:
        1. Normal Entry: Click TP -> Dialog Opens -> Click Arrow.
        2. Order Ready: Click TP -> Order Collected -> Wait -> Retry Click TP -> Dialog Opens.
        """
        max_attempts = 3

        for attempt in range(max_attempts):
            if not adb_tap(self.x, self.y):
                self.logger.warning(f"Entry tap failed for TP {self.id}; retrying")
                static_wait("retry_delay")
                continue

            arrow = None
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                screenshot = get_cached_screenshot(force_fresh=True)
                if screenshot is not None:
                    arrow = find_best_match(screenshot, "tp-entry-arrow", 0.8)
                    if arrow:
                        break
                    if template_present(screenshot, "check-if-inside-tp"):
                        # Entered directly (handled by caller's adaptive wait as well)
                        TradingPost._stationed_tp_id = self.id
                        return True
                time.sleep(0.1)

            if arrow:
                logger.debug(f"Clicking 'tp-entry-arrow' at ({arrow['x']}, {arrow['y']})")
                if not adb_tap(arrow["x"], arrow["y"]):
                    self.logger.warning(f"Entry arrow tap failed for TP {self.id}; retrying")
                    static_wait("retry_delay")
                    continue
                TradingPost._stationed_tp_id = self.id
                return True

            self.logger.info(
                f"Entry dialog did not appear (Attempt {attempt+1}). Assuming Order Collection."
            )
            static_wait("order_collection_animation")

        self.logger.error(f"Failed to enter Trading Post {self.id} after {max_attempts} attempts.")
        return False

    def _enter_workers_section(self) -> Tuple[bool, int]:
        if is_workers_section_open():
            return True, 0

        static_wait("pre_workers_click")
        success = tap_coord("tp_workers_entry_button")
        if not success:
            x, y = SCREEN_COORDS['tp_workers_entry_button']
            success, _ = click_region((x - 5, y - 5, x + 5, y + 5), max_retries=1)

        if success:
            loaded = adaptive_wait(
                "tp_workers_section_load", is_workers_section_open, timeout=8
            )
            return loaded, 0

        return False, 0

    # --- Scanning ---
    def _update_execution_time(self) -> bool:
        with self._ensure_inside_tp() as ready:
            if not ready:
                return False

            region = SCREEN_COORDS['order_timer_scan_region']
            for attempt in range(3):
                screenshot = get_cached_screenshot(force_fresh=(attempt > 0))
                timer = read_timer_from_region(*region, screenshot=screenshot)

                if timer is not None:
                    self.execution_time = time.time() + timer
                    ist, rem = get_ist_time_and_remaining(self.execution_time)
                    self.logger.info(f"Next execution {ist} (in {rem})")
                    return True

                if attempt < 2:
                    time.sleep(0.25)

        self.logger.error("Failed to read order timer after 3 attempts")
        return False

    # --- Scheduling ---
    @classmethod
    def _push_event(cls, tp: 'TradingPost', event_time: float, is_curse: bool):
        # Replace any existing event of the same type for this TP
        cls._curse_uncurse_queue[:] = [
            e for e in cls._curse_uncurse_queue
            if not (e[2].id == tp.id and e[3] == is_curse)
        ]
        heapq.heapify(cls._curse_uncurse_queue)
        cls._seq_counter += 1
        heapq.heappush(cls._curse_uncurse_queue, (event_time, cls._seq_counter, tp, is_curse))

    def _schedule_curse(self, prelay: Optional[float] = None):
        if self.execution_time <= 0:
            return
        if prelay is None:
            prelay = CURSE_PRELAY
        curse_time = self.execution_time - prelay
        self._push_event(self, curse_time, True)
        ist, _ = get_ist_time_and_remaining(curse_time)
        self.logger.debug(f"Scheduled CURSE at {ist}")

    def _schedule_uncurse(self, delay: Optional[float] = None):
        if self.execution_time <= 0:
            return
        if delay is None:
            delay = UNCURSE_DELAY
        uncurse_time = self.execution_time + delay
        self._push_event(self, uncurse_time, False)
        ist, _ = get_ist_time_and_remaining(uncurse_time)
        self.logger.debug(f"Scheduled UNCURSE at {ist}")

    def _schedule_retry(self, is_curse: bool, delay: float = 15.0):
        now = time.time()
        if is_curse:
            # The curse event time is when the final swap runs; the protocol wakes
            # CURSE_EXECUTION_BUFFER earlier, so the retry itself is the event time.
            event_time = now + delay
        else:
            intended_time = (
                self.execution_time + UNCURSE_DELAY if self.execution_time > 0 else 0.0
            )
            if intended_time > now:
                # Never uncurse before the order has completed. Start the retry
                # wake-up after `delay` while keeping the action at/after the
                # originally intended uncurse time.
                event_time = max(intended_time, now + CURSE_EXECUTION_BUFFER + delay)
            else:
                # Order already completed; uncurse waits until event_time.
                event_time = now + delay
        self._push_event(self, event_time, is_curse)
        type_str = "CURSE" if is_curse else "UNCURSE"
        self.logger.warning(f"Scheduled {type_str} retry in {delay:.0f}s")

    # --- Worker Logic ---
    def _identify_assigned_workers(self) -> List[str]:
        screenshot = get_cached_screenshot()
        if screenshot is None:
            screenshot = get_cached_screenshot(force_fresh=True)
        if screenshot is None:
            return []

        regions = [
            SCREEN_COORDS['productivity_worker_1_region'],
            SCREEN_COORDS['productivity_worker_2_region'],
            SCREEN_COORDS['productivity_worker_3_region'],
        ]
        used_names: Set[str] = set()
        workers: List[str] = []

        for region in regions:
            ranked = find_templates_in_region(
                screenshot,
                WorkerConfig.TEMPLATE_NAMES,
                region=tuple(region),
                threshold=0.78,
            )
            candidates = sorted(
                ranked.items(), key=lambda item: item[1]["confidence"], reverse=True
            )
            candidates = [
                (tpl, match)
                for tpl, match in candidates
                if WorkerConfig.TEMPLATE_TO_NAME.get(tpl) not in used_names
            ]

            worker_name = None
            if candidates:
                top_tpl, top_match = candidates[0]
                runner_up_score = (
                    candidates[1][1]["confidence"] if len(candidates) > 1 else 0.0
                )
                if top_match["confidence"] - runner_up_score >= WORKER_TEMPLATE_MIN_MARGIN:
                    worker_name = WorkerConfig.TEMPLATE_TO_NAME.get(top_tpl)

            if not worker_name:
                self.logger.error(
                    f"Could not identify a registered worker in region {region} "
                    f"(ambiguous or unreadable name)"
                )
                return []

            if worker_name in used_names:
                self.logger.error(
                    f"Worker '{worker_name}' identified in multiple slots; aborting"
                )
                return []

            used_names.add(worker_name)
            workers.append(worker_name)

        if len(set(workers)) != len(regions):
            self.logger.error("Could not identify three distinct productivity workers")
            return []
        return workers

    def _save_productivity_workers(self) -> Tuple[bool, int]:
        workers = self._identify_assigned_workers()
        self.productivity_workers = workers
        if not workers:
            return False, 0

        self.logger.info(f"Saved workers: {self.productivity_workers}")
        _remember_productivity_workers(self.id, self.productivity_workers)
        return True, 0

    def _guard_curse_workers_after_rescan(self) -> str:
        """Check assigned workers during TP scan and undo leftover curse swaps.

        Returns ``"ok"`` when no recovery is needed, ``"restored"`` when the
        previous productivity workers were restored, or ``"failed"`` when the
        guard could not read/restore safely (caller retries initialization).
        """
        previous = getattr(self, "_previous_workers_by_tp", {}).get(self.id)
        if not _valid_productivity_worker_list(previous):
            return "ok"

        entered, _ = self._enter_workers_section()
        if not entered:
            self.logger.error("Worker recovery guard: failed to open workers section")
            return "failed"

        current = self._identify_assigned_workers()
        if not current:
            self.logger.error("Worker recovery guard: failed to read assigned workers")
            self._cancel_worker_section()
            return "failed"

        if set(current) != set(WorkerConfig.CURSE_WORKERS):
            self.logger.debug(
                "Worker recovery guard: assigned workers are not curse workers"
            )
            self._cancel_worker_section()
            self.productivity_workers = current
            return "ok"

        self.logger.warning(
            f"Detected curse workers {current} during TP scan; "
            f"restoring previous productivity workers {previous}"
        )
        if not self._deselect_all_workers():
            self.logger.error("Worker recovery guard: failed to deselect curse workers")
            self._cancel_worker_section()
            return "failed"
        if not self._select_workers(previous):
            self.logger.error("Worker recovery guard: failed to select productivity workers")
            self._cancel_worker_section()
            return "failed"
        if not self._confirm_workers():
            self.logger.error("Worker recovery guard: failed to confirm restored workers")
            self._cancel_worker_section()
            return "failed"

        self.productivity_workers = list(previous)
        self._curse_workers_confirmed = False
        self._curse_workers_saved = False
        self._curse_prepared = False
        self.is_cursed = False
        TradingPost._stationed_tp_id = self.id
        _remember_productivity_workers(self.id, previous)
        self._collect_orders(max_attempts=1)
        self.logger.info(
            f"Restored productivity workers {self.productivity_workers} on TP {self.id}"
        )
        return "restored"

    def _sort_workers(self):
        # Only the last sort tab determines ordering. Tapping Trust and then Skill
        # was redundant: the final state is the same Skill sort, minus one tap/wait.
        if not tap_coord("worker_sort_skill"):
            click_template(
                "worker-list-sort-by-skill",
                timing_key="worker_list_ready",
                wait_after=False,
            )
        static_wait("worker_list_ready")

    def _tap_category(self, category: str) -> bool:
        icons = SCREEN_COORDS.get('operator_category_icons', {})
        coord = icons.get(category.lower())
        if coord:
            return adb_tap(int(coord[0]), int(coord[1]))
        template_name = f"operator-categories-{category.lower()}-icon"
        success, _ = click_template(
            template_name, timing_key="category_filter_switch", wait_after=False
        )
        return success

    def _select_visible_targets(
        self,
        visible: List[Tuple[str, str, Dict]],
        screenshot: Optional[np.ndarray],
    ) -> Set[str]:
        """Select visible worker cards and verify each shows the selected border."""
        confirmed: Set[str] = set()
        remaining: 'OrderedDict[str, Tuple[str, Dict]]' = OrderedDict()

        for name, tpl, match in visible:
            if is_worker_card_selected(screenshot, match):
                confirmed.add(name)
            else:
                remaining[name] = (tpl, match)

        for attempt in range(WORKER_SELECTION_MAX_ATTEMPTS):
            if not remaining:
                return confirmed
            items = list(remaining.items())
            for idx, (name, (tpl, match)) in enumerate(items):
                self.logger.debug(
                    f"Clicking '{tpl}' at ({match['x']}, {match['y']}) "
                    f"(attempt {attempt + 1})"
                )
                if not adb_tap(match["x"], match["y"]):
                    self.logger.warning(
                        f"Tap failed for '{tpl}' at ({match['x']}, {match['y']})"
                    )
                if idx + 1 < len(items):
                    time.sleep(0.1)

            def all_selected() -> bool:
                frame = get_cached_screenshot()
                if frame is None:
                    return False
                return all(
                    is_worker_card_selected(frame, match)
                    for _, (_, match) in remaining.items()
                )

            if adaptive_wait(
                "worker_selection_feedback",
                all_selected,
                timeout=WORKER_SELECTION_TIMEOUT,
            ):
                confirmed.update(remaining.keys())
                return confirmed

            frame = get_cached_screenshot(force_fresh=True)
            for name in list(remaining):
                if frame is not None and is_worker_card_selected(frame, remaining[name][1]):
                    confirmed.add(name)
                    del remaining[name]
            if remaining:
                self.logger.warning(
                    f"Worker selection not confirmed after attempt {attempt + 1}: "
                    f"{list(remaining)}"
                )

        return confirmed

    def _select_known_targets(self, targets: List[Tuple[str, str]]) -> bool:
        pending = OrderedDict((name, tpl) for name, tpl in targets)
        swipes = 0
        misses = 0

        while pending:
            screenshot = get_cached_screenshot(force_fresh=True)
            found = {}
            if screenshot is not None:
                found = find_templates_in_region(
                    screenshot,
                    list(pending.values()),
                    region=WORKER_GRID_REGION,
                    threshold=0.78,
                )

            if found:
                misses = 0
                visible = [
                    (name, tpl, found[tpl])
                    for name, tpl in pending.items()
                    if tpl in found
                ]
                confirmed = self._select_visible_targets(visible, screenshot)
                for name, tpl, match in visible:
                    if name not in confirmed:
                        self.logger.error(
                            f"Failed to select '{name}' ({tpl}); aborting selection"
                        )
                        return False
                    del pending[name]

                if not pending:
                    return True

                # Selection doesn't move the grid; scroll straight to the next page.
                if swipes >= WORKER_SEARCH_MAX_SWIPES:
                    break
                if not slow_swipe_left():
                    self.logger.error("Failed to swipe worker list; aborting search")
                    break
                swipes += 1
                continue

            if misses < 1:
                misses += 1
                time.sleep(0.15)
                continue

            if swipes >= WORKER_SEARCH_MAX_SWIPES:
                break

            if not slow_swipe_left():
                self.logger.error("Failed to swipe worker list; aborting search")
                break
            swipes += 1
            misses = 0

        for name in pending:
            self.logger.warning(f"Failed to find {name}")
        return not pending

    def _select_workers(self, worker_names: Iterable[str]) -> bool:
        names = [n for n in worker_names if n]
        if not names:
            return False

        unknown = [name for name in names if name not in WorkerConfig.WORKERS]
        if unknown:
            self.logger.error(
                f"Refusing to select unregistered worker name(s): {unknown}"
            )
            return False
        if len(set(names)) != len(names):
            self.logger.error(f"Refusing to select duplicate worker(s): {names}")
            return False

        known_groups: 'OrderedDict[str, List[Tuple[str, str]]]' = OrderedDict()
        for worker_name in names:
            category, template_name = WorkerConfig.WORKERS[worker_name]
            known_groups.setdefault(category, []).append((worker_name, template_name))

        self._sort_workers()

        for category, targets in known_groups.items():
            if not self._tap_category(category):
                self.logger.error(f"Failed to switch to category {category}")
                return False
            static_wait("category_filter_switch")
            if not self._select_known_targets(targets):
                return False

        return True

    def _deselect_all_workers(self) -> bool:
        screenshot = get_cached_screenshot()
        if screenshot is not None and not any_worker_card_selected(screenshot):
            return True

        def tap_deselect_all() -> bool:
            if tap_coord("tp_workers_deselect_all"):
                return True
            success, _ = click_template(
                "tp-workers-deselect-all-button", wait_after=False, max_retries=1
            )
            return success

        def none_selected() -> bool:
            frame = get_cached_screenshot()
            return frame is not None and not any_worker_card_selected(frame)

        def retap_if_still_selected() -> bool:
            frame = get_cached_screenshot()
            if frame is None or not any_worker_card_selected(frame):
                return False
            self.logger.warning(
                "Deselect All tap not registered yet (cards remain selected); re-tapping"
            )
            return tap_deselect_all()

        if not tap_deselect_all():
            return False
        if adaptive_wait(
            "worker_deselect_all",
            none_selected,
            timeout=WORKER_DESELECT_TIMEOUT,
            retry_action=retap_if_still_selected,
            retry_interval=WORKER_DESELECT_RETAP_INTERVAL,
        ):
            return True
        self.logger.error("Failed to clear selected workers")
        return False

    def _cancel_worker_section(self) -> None:
        """Close an unconfirmed worker panel with BACK so changes are not saved."""
        try:
            frame = get_cached_screenshot()
            if frame is None or not is_workers_section_open(frame):
                return
            self.logger.debug("Closing unconfirmed worker panel with BACK")
            adb_back_key()

            def closed() -> bool:
                current = get_cached_screenshot()
                return current is not None and not is_workers_section_open(current)

            wait_until(closed, timeout=3.0, description="worker panel close")
        except Exception as e:
            self.logger.warning(f"Failed to close worker panel: {e}")

    # --- Actions ---
    def _tap_confirm(self) -> bool:
        if tap_coord("tp_workers_confirm"):
            return True
        success, _ = click_template(
            "tp-workers-confirm-button", wait_after=False, max_retries=1
        )
        return success

    def _confirm_workers(self) -> bool:
        if not self._tap_confirm():
            return False

        def panel_closed() -> bool:
            screenshot = get_cached_screenshot()
            if screenshot is None:
                return False
            # Wait until the worker panel is gone AND the TP detail page is
            # visible again. Accepting the first panel-closed transition frame
            # can misclassify the screen as "not in TP" and send the bot back
            # through base navigation just to re-read the timer.
            return (not is_workers_section_open(screenshot)) and is_inside_tp(screenshot)

        def retap_if_still_open() -> bool:
            screenshot = get_cached_screenshot()
            if screenshot is None or not is_workers_section_open(screenshot):
                return False
            self.logger.warning(
                "Worker confirm tap not registered yet (panel still open); re-tapping confirm"
            )
            return self._tap_confirm()

        return adaptive_wait(
            "worker_confirmation_dialog",
            panel_closed,
            timeout=WORKER_CONFIRM_TIMEOUT,
            retry_action=retap_if_still_open,
            retry_interval=WORKER_CONFIRM_RETAP_INTERVAL,
        )

    def _prepare_worker_panel_for_curse(self) -> bool:
        """Enter the worker panel and save productivity workers without confirming."""
        entered, _ = self._enter_workers_section()
        if not entered:
            self.logger.error("Failed to open workers section")
            return False

        if getattr(self, "_curse_workers_confirmed", False) or getattr(self, "_curse_workers_saved", False):
            saved = True
        else:
            saved, _ = self._save_productivity_workers()
            if saved:
                self._curse_workers_saved = True
        if not saved:
            self.logger.error("Failed to save productivity workers; aborting curse before changing workers")
            return False
        return True

    def prepare_curse(self) -> bool:
        """Navigate to this TP and open/save the worker panel well before the swap window."""
        if getattr(self, "_curse_prepared", False):
            return True
        with self._ensure_inside_tp() as inside:
            if not inside:
                self._curse_prepared = False
                return False
            if not self._prepare_worker_panel_for_curse():
                self._cancel_worker_section()
                self._curse_prepared = False
                return False
            self._curse_prepared = True
            return True

    def curse(self, use_drones: bool = False) -> Tuple[bool, int]:
        start_time = time.time()
        self.logger.info("Executing CURSE")

        with self._ensure_inside_tp() as inside:
            if not inside:
                self._curse_prepared = False
                return False, 0

            if not getattr(self, "_curse_prepared", False):
                if not self._prepare_worker_panel_for_curse():
                    self._curse_prepared = False
                    return False, 0
                self._curse_prepared = True

            if not self._deselect_all_workers():
                self.logger.error("Failed to deselect current workers; aborting curse")
                self._curse_prepared = False
                self._cancel_worker_section()
                return False, 0

            if not self._select_workers(WorkerConfig.CURSE_WORKERS):
                self.logger.error("Failed to select curse workers; aborting curse before confirm")
                self._curse_prepared = False
                self._cancel_worker_section()
                return False, 0

            if not self._confirm_workers():
                self.logger.error("Failed to confirm worker selection")
                self._curse_prepared = False
                self._cancel_worker_section()
                return False, 0

            self._curse_prepared = False
            self._curse_workers_confirmed = True
            self.is_cursed = True
            TradingPost._stationed_tp_id = self.id

            if use_drones:
                drone_ok = self._use_drones()
                collected = self._collect_orders(max_attempts=2) if drone_ok else False
                if drone_ok and collected:
                    duration = time.time() - start_time
                    self.logger.info(f"CURSE (with drones) complete in {duration:.2f}s")
                    return self.uncurse()
                self.logger.warning(
                    "Drones path did not finish order collection; falling back to normal handling"
                )
                if self._collect_orders(max_attempts=1):
                    self.logger.info("Order already ready; uncursing")
                    return self.uncurse()

            if self._collect_orders(max_attempts=1):
                self.logger.info(
                    "Order had already finished on assignment(Cursed too close). Uncursing..."
                )
                duration = time.time() - start_time
                self.logger.info(f"CURSE complete in {duration:.2f}s")
                return self.uncurse()

            if self._update_execution_time():
                self._schedule_uncurse()
                duration = time.time() - start_time
                self.logger.info(f"CURSE complete in {duration:.2f}s")
                return True, 0

            self.logger.warning("Could not read order timer after curse; attempting recovery")
            if self._collect_orders(max_attempts=2):
                return self.uncurse()

            self.logger.info("Unknown error during curse. Restoring workers...")
            return self.uncurse()
        return False, 0

    def uncurse(self) -> Tuple[bool, int]:
        start_time = time.time()
        self._curse_prepared = False
        self.logger.info("Executing UNCURSE")

        with self._ensure_inside_tp() as inside:
            if not inside:
                return False, 0

            if not self.productivity_workers:
                self.logger.error("No saved workers; aborting uncurse to avoid clearing trading post")
                return False, 0

            entered, _ = self._enter_workers_section()
            if not entered:
                self.logger.error("Failed to open workers section")
                return False, 0

            if not self._deselect_all_workers():
                self.logger.error("Failed to deselect current workers; aborting uncurse")
                self._cancel_worker_section()
                return False, 0

            if not self._select_workers(self.productivity_workers):
                self.logger.error("Failed to select original workers; aborting uncurse before confirm")
                self._cancel_worker_section()
                return False, 0

            if not self._confirm_workers():
                self.logger.error("Failed to confirm worker selection")
                self._cancel_worker_section()
                return False, 0

            self._curse_workers_confirmed = False
            self._curse_workers_saved = False
            self.is_cursed = False
            TradingPost._stationed_tp_id = self.id

            # If the order completed while we waited inside, collect it now to start the next one
            self._collect_orders(max_attempts=2)

            if self._update_execution_time():
                self._schedule_curse()
                duration = time.time() - start_time
                self.logger.info(f"UNCURSE complete in {duration:.2f}s")
                return True, 0

            self.logger.error("Failed to read next order timer after uncurse")
        return False, 0

    def _use_drones(self) -> bool:
        def is_tp_order_ready():
            screenshot = get_cached_screenshot()
            if screenshot is None:
                return False
            return template_present(screenshot, "tp-order-ready-to-deliver")

        success, _ = click_template(
            "tp-use-drones-icon", max_retries=2, wait_after=False
        )
        if not success:
            return False

        success, _ = click_template(
            "tp-use-drones-max-icon",
            max_retries=2,
            timing_key="drone_interface_load",
            wait_after=False,
        )
        if not success:
            return False

        success, _ = click_template(
            "tp-use-drones-confirm-button",
            max_retries=2,
            timing_key="drone_interface_load",
            wait_after=False,
        )
        if not success:
            return False

        return adaptive_wait("drone_animation", is_tp_order_ready, timeout=12)

    def _collect_orders(self, max_attempts: int = 2) -> bool:
        """
        Checks for order and collects it.
        Returns True if an order was actually collected.
        """
        for attempt in range(max_attempts):
            screenshot = get_cached_screenshot(force_fresh=(attempt > 0))
            if screenshot is not None:
                match = find_best_match(screenshot, "tp-order-ready-to-deliver", 0.8)
                if match:
                    self.logger.debug(
                        f"Clicking 'tp-order-ready-to-deliver' at ({match['x']}, {match['y']})"
                    )
                    if adb_tap(match["x"], match["y"]):
                        static_wait("order_collection_animation")
                        return True
                    self.logger.warning("Failed to tap ready order; retrying")

            if attempt + 1 < max_attempts:
                time.sleep(0.2)

        return False

    # --- Protocol ---
    @classmethod
    def _has_conflict(cls, tp: 'TradingPost', task_time: float) -> bool:
        horizon = CURSE_CLUSTER_WINDOW
        # Base reference on this event's scheduled curse time (= completion - prelay),
        # which is accurate for both initial events and curse retries; tp.execution_time
        # can be stale after a retry was scheduled.
        reference_completion = task_time + CURSE_PRELAY

        for event_time, _, other_tp, is_curse in list(cls._curse_uncurse_queue):
            if other_tp.id == tp.id or not is_curse:
                continue
            other_completion = event_time + CURSE_PRELAY
            if abs(other_completion - reference_completion) <= horizon:
                return True

        # Already-cursed TPs have popped their CURSE event, so track their
        # actual order completion time explicitly.
        for other in list(cls._instances):
            if other.id == tp.id or not getattr(other, "is_cursed", False):
                continue
            other_completion = getattr(other, "execution_time", 0.0)
            if other_completion > 0 and abs(other_completion - reference_completion) <= horizon:
                return True
        return False

    @classmethod
    def _needs_wake_validation(cls, now: float) -> bool:
        """Validate after waking only when there was a real idle gap since the
        last action/validation; close-timer TP events share one validation."""
        last_activity = max(cls._last_validation_time, cls._last_action_time)
        return last_activity <= 0 or (now - last_activity) > CURSE_CLUSTER_WINDOW

    @classmethod
    def _maybe_collect_notifications(cls):
        """Collect factory products and missed TP orders in a long idle gap.

        The next queued event must be a CURSE whose wake time is farther away
        than the conflict/cluster threshold. Do not touch the validation/action
        timestamps here: the next CURSE must still run wake-time validation and
        reset navigation/stationed state itself.

        Returns the ``CollectionResult`` (or None when skipped/failed).
        """
        if not FACTORY_COLLECTION_ENABLED:
            return None
        if not cls._curse_uncurse_queue:
            return None

        next_task_time, _, _, next_is_curse = cls._curse_uncurse_queue[0]
        if not next_is_curse:
            return None

        now = time.time()
        next_wake = next_task_time - CURSE_EXECUTION_BUFFER
        if next_wake - now <= CURSE_CLUSTER_WINDOW:
            return None
        if (
            cls._last_factory_collection_time > 0
            and now - cls._last_factory_collection_time < FACTORY_COLLECTION_COOLDOWN
        ):
            return None

        logger.info(
            f"Long TP idle window ({next_wake - now:.0f}s before next wake); "
            "running notification collection before sleeping"
        )
        cls._last_factory_collection_time = now
        cls._stationed_tp_id = None
        try:
            return collect_factory_products()
        except Exception as e:
            logger.error(f"Notification collection failed: {e}", exc_info=True)
            return None

    @classmethod
    def reset_state(cls):
        """Clear process-wide scheduling state before a fresh TP scan."""
        cls._instances.clear()
        cls._curse_uncurse_queue.clear()
        cls._seq_counter = 0
        cls._stationed_tp_id = None
        cls._last_validation_time = 0.0
        cls._last_action_time = 0.0
        cls._last_factory_collection_time = 0.0

    @classmethod
    def initiate_cursing_protocol(cls):
        logger.info(
            f"Protocol Started: Buffer={CURSE_EXECUTION_BUFFER}s, Preelay={CURSE_PRELAY}s, "
            f"Conflict Threshold={CURSE_CONFLICT_THRESHOLD}s, StayInsideTP={STAY_INSIDE_TP}"
        )
        cls._last_validation_time = 0.0
        cls._last_action_time = 0.0

        while True:
            current_event = None
            try:
                if not cls._curse_uncurse_queue:
                    logger.info("Queue empty, checking in 60s...")
                    time.sleep(60)
                    continue

                task_time, _, tp, is_curse = cls._curse_uncurse_queue[0]
                now = time.time()
                wake_time = task_time - CURSE_EXECUTION_BUFFER

                if now < wake_time:
                    sleep_time = wake_time - now
                    ist, rem = get_ist_time_and_remaining(task_time)
                    type_str = "CURSE" if is_curse else "UNCURSE"
                    logger.info(f"Next: TP {tp.id} {type_str} at {ist}. Sleeping {sleep_time:.1f}s")
                    time.sleep(sleep_time)
                    continue

                current_event = heapq.heappop(cls._curse_uncurse_queue)
                action_success = False

                if is_curse:
                    if cls._needs_wake_validation(now):
                        logger.info("Running login session validation after wake before curse...")
                        try:
                            validated = validate_login_session()
                        except Exception as e:
                            logger.error(f"Login validation failed: {e}", exc_info=True)
                            validated = False

                        if not validated:
                            logger.error("Login validation failed; scheduling curse retry")
                            tp._schedule_retry(True, delay=15)
                            current_event = None
                            continue

                        cls._last_validation_time = time.time()
                        # Validation navigates to home and closes the inbox
                        cls._stationed_tp_id = None

                    if is_login_expired():
                        logger.warning("Login expired prompt detected before curse; logging in...")
                        if perform_login():
                            cls._last_validation_time = time.time()
                            cls._stationed_tp_id = None
                        else:
                            logger.error("Login recovery failed; scheduling retry")
                            tp._schedule_retry(True, delay=30)
                            current_event = None
                            continue

                    if getattr(tp, "execution_time", 1.0) <= 0:
                        logger.warning(
                            f"TP {tp.id} has no known order timer; retrying initialization"
                        )
                        tp._initialize()
                        current_event = None
                        continue

                    # Prepare navigation/worker panel during the buffer/prelay lead
                    # window, then wait until the planned swap time.
                    prep_time = task_time - CURSE_PREP_LEAD
                    prep_wait = prep_time - time.time()
                    if prep_wait > 0:
                        logger.debug(
                            f"Waiting {prep_wait:.1f}s before preparing curse TP {tp.id}"
                        )
                        time.sleep(prep_wait)

                    if not tp.prepare_curse():
                        logger.warning(f"TP {tp.id} CURSE preparation failed; scheduling retry")
                        tp._schedule_retry(True, delay=15)
                        current_event = None
                        continue

                    wait = task_time - time.time()
                    if wait > 0:
                        logger.debug(f"Waiting {wait:.1f}s before curse TP {tp.id}")
                        time.sleep(wait)

                    use_drones = cls._has_conflict(tp, task_time)
                    if use_drones:
                        logger.info(f"Conflict detected for TP {tp.id}, using drones.")

                    success, _ = tp.curse(use_drones)
                    action_success = bool(success)
                    if not success:
                        logger.warning(f"TP {tp.id} CURSE failed; scheduling retry")
                        tp._schedule_retry(True, delay=15)
                else:
                    if is_login_expired():
                        logger.warning("Login expired prompt detected before uncurse; logging in...")
                        if perform_login():
                            cls._last_validation_time = time.time()
                            cls._stationed_tp_id = None
                        else:
                            logger.error("Login recovery failed; scheduling retry")
                            tp._schedule_retry(False, delay=30)
                            current_event = None
                            continue

                    if STAY_INSIDE_TP:
                        if not tp._is_inside_this_tp():
                            # ensure_inside() tries a direct sidebar TP switch first
                            # and falls back to the base navigation route internally.
                            if not tp.ensure_inside():
                                logger.warning(f"TP {tp.id} UNCURSE pre-entry failed")
                    else:
                        cls._stationed_tp_id = None
                        reach_base_left_side()

                    wait = task_time - time.time()
                    if wait > 0:
                        logger.debug(f"Waiting {wait:.1f}s before uncurse TP {tp.id}")
                        time.sleep(wait)

                    success, _ = tp.uncurse()
                    action_success = bool(success)
                    if not success:
                        logger.warning(f"TP {tp.id} UNCURSE failed; scheduling retry")
                        tp._schedule_retry(False, delay=15)

                if action_success:
                    cls._last_action_time = time.time()
                current_event = None

                # Notification collection is low priority: only in a long idle
                # gap after a successful UNCURSE, before sleeping until the next
                # CURSE. If a missed TP order was collected, return to the
                # outer loop so all TP timers/schedules are rebuilt from a fresh
                # scan (same flow as startup).
                if action_success and not is_curse:
                    collection = cls._maybe_collect_notifications()
                    if getattr(collection, "tp_orders_collected", False):
                        logger.info(
                            "Trading Post order collected via notification bar; "
                            "restarting full TP timer scan"
                        )
                        return True

            except Exception as e:
                logger.error(f"Protocol Error: {e}", exc_info=True)
                if current_event is not None:
                    try:
                        _, _, failed_tp, failed_is_curse = current_event
                        failed_tp._curse_prepared = False
                        already_queued = any(
                            event[2].id == failed_tp.id
                            and event[3] == failed_is_curse
                            for event in cls._curse_uncurse_queue
                        )
                        if not already_queued:
                            failed_tp._schedule_retry(failed_is_curse, delay=20)
                    except Exception as schedule_error:
                        logger.error(f"Failed to schedule retry: {schedule_error}")

                try:
                    logger.info("Attempting session recovery...")
                    cls._stationed_tp_id = None
                    if is_workers_section_open():
                        adb_back_key()
                        static_wait("post_click_wait")
                    if validate_login_session():
                        logger.info("Session recovered. Resuming protocol immediately.")
                        cls._last_validation_time = time.time()
                    else:
                        logger.error(
                            "Session recovery validation failed; "
                            "keeping validation stale for next curse"
                        )
                except Exception as recovery_error:
                    logger.error(f"Recovery failed: {recovery_error}")
                time.sleep(5)


def _scan_and_initialize_trading_posts(
    previous_workers_by_tp: Optional[Dict[int, List[str]]] = None,
) -> None:
    if not reach_base_left_side():
        raise RuntimeError("Failed to reach trading post overview on base left side")
    tps = find_trading_posts()
    if not tps:
        raise RuntimeError("No trading posts found on base left side")
    # Base card order does not necessarily match sidebar tab numbering (01/02).
    # For an unknown card, enter it from base and detect its sidebar tab number.
    # Once only one tab number remains unassigned, the remaining card can be
    # initialized via the direct sidebar switch.
    remaining_ids = set(range(1, len(tps) + 1))
    for match in tps:
        if len(remaining_ids) == 1:
            tp_id = next(iter(remaining_ids))
        else:
            tp_id = None
        if previous_workers_by_tp:
            tp = TradingPost(
                match["x"], match["y"], tp_id, previous_workers_by_tp
            )
        else:
            tp = TradingPost(match["x"], match["y"], tp_id)
        if tp.id is None:
            raise RuntimeError(
                f"Failed to identify sidebar tab for trading post at ({match['x']}, {match['y']})"
            )
        remaining_ids.discard(tp.id)


def handle_trading_posts():
    restart = False
    while True:
        saved_collection_time = getattr(
            TradingPost, "_last_factory_collection_time", 0.0
        )
        known_workers = _known_productivity_workers_snapshot()
        TradingPost.reset_state()
        if restart:
            # Keep the notification-collection cooldown across the in-process
            # rescan; validation/action timestamps intentionally reset so the
            # next CURSE still performs wake-time login validation.
            TradingPost._last_factory_collection_time = saved_collection_time

        try:
            _scan_and_initialize_trading_posts(known_workers)
        except RuntimeError as e:
            if not restart:
                raise
            logger.error(
                f"TP timer rescan after notification collection failed: {e}"
            )
            try:
                if validate_login_session():
                    logger.info("Session validated; retrying TP rescan")
            except Exception as recovery_error:
                logger.error(f"TP rescan recovery failed: {recovery_error}")
            time.sleep(5)
            continue

        restart = bool(TradingPost.initiate_cursing_protocol())
        if not restart:
            return
