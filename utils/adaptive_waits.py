"""
Open-loop wait timing optimizer - only for blind sleeps and action retry delays.

Closed-loop condition waits (`adaptive_wait` / `wait_until`) use their own
validator-based polling and must NOT be listed here: their duration depends on
UI/network latency and is not something to pre-sleep for.
"""

import time
import numpy as np
import pickle
import os
import random
from collections import deque
from typing import Dict, Tuple
from utils.config_loader import get_config_value
from utils.logger import logger

class WaitOptimizer:
    """Optimizes wait times for specific operations with smart deltas."""
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized: return
        
        self.logger = logger
        self.enabled = get_config_value("adaptive_waits.enabled", True)
        self.aggressiveness = get_config_value("adaptive_waits.aggressiveness", 0.7)
        self.save_file = get_config_value("adaptive_waits.save_file", "config/adaptive_waits.pkl")
        self.max_retries = get_config_value("adaptive_waits.max_retries", 4)
        self.action_max_retries = get_config_value("adaptive_waits.action_max_retries", 3)
        
        self.history: Dict[str, deque] = {}
        self.convergence_data = {}
        
        self.success_delta = 0.97
        self.retry_expansion = 1.35
        self.stability_threshold = 5
        self.convergence_margin = 0.1
        
        self.default_waits = self._get_initial_defaults()
        self._load_saved_waits()
        self.logger.info(f"WaitOptimizer initialized (enabled: {self.enabled}, max_retries: {self.max_retries})")
        self._initialized = True

    def _get_initial_defaults(self) -> Dict[str, float]:
        """Timings that are actually used as open-loop sleeps/pre-click delays.

        Keep this list limited to:
        - input/animation settle delays (`static_wait`)
        - action retry delays used by click/region/text helper retry loops
        Closed-loop condition waits (polling a screenshot/template) belong in
        `adaptive_wait` / `wait_until` with a timeout, not here.
        """
        return {
            # --- Navigation & Base ---
            "nav_back_click": 0.5,
            "base_left_side_position": 0.5,

            # --- Trading Post Static Guards ---
            "pre_workers_click": 0.5,

            # --- Worker Management Static Guards / Action Retry ---
            "worker_list_ready": 0.15,
            "category_filter_switch": 0.15,

            # --- Drones & Orders ---
            "drone_interface_load": 0.25,
            "order_collection_animation": 1.0,

            # --- Input / Click Action Delays ---
            "swipe_completion": 0.2,
            "slow_swipe_completion": 0.2,
            "template_click": 0.2,
            "region_click": 0.25,
            "retry_delay": 0.5,
            "screen_transition": 0.35,

            # --- Login Action Retry Delays ---
            "inbox_open_click": 0.3,
            "server_check_delay": 2.5,
            "error_confirm_click": 1.0,
            "login_start_click": 7.0,

            # --- Post-Action Delays ---
            "post_click_wait": 0.3,
            "post_region_click": 0.3,
            "post_template_find": 0.2,
            "post_navigation": 0.5,

            # --- Text Action Retry ---
            "text_find": 0.5,
        }
    
    def _load_saved_waits(self):
        if not os.path.exists(self.save_file): return
        try:
            with open(self.save_file, 'rb') as f:
                saved_data = pickle.load(f)
            self.logger.debug(f"Importing saved waits from {self.save_file}...")
            for k, v in saved_data.get('waits', {}).items():
                if k not in self.default_waits:
                    # Ignore obsolete/closed-loop keys from older pickles so they
                    # do not leak back into the learned static timing table.
                    self.logger.debug(
                        f"Ignoring obsolete wait key '{k}'={v:.2f}s (not in static wait defaults)"
                    )
                    continue
                self.default_waits[k] = v
            self.logger.debug("Importing completed.")
            self.history = {
                k: v for k, v in saved_data.get('history', {}).items()
                if k in self.default_waits
            }
            self.convergence_data = {
                k: v for k, v in saved_data.get('convergence', {}).items()
                if k in self.default_waits
            }
            self.logger.info(f"Loaded saved wait times from {self.save_file}")
        except Exception as e:
            self.logger.warning(f"Failed to load saved wait times: {e}")
    
    def save_waits(self):
        if not self.enabled: return
        try:
            parent = os.path.dirname(self.save_file)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self.save_file, 'wb') as f:
                pickle.dump({'waits': self.default_waits, 'history': self.history, 'convergence': self.convergence_data}, f)
        except Exception as e:
            self.logger.error(f"Failed to save wait times: {e}")
    
    def get_wait_time(self, wait_type: str, min_wait: float = 0.05) -> float:
        if not self.enabled:
            return max(min_wait, self.default_waits.get(wait_type, 0.5))
        
        base = self.default_waits.get(wait_type, 0.5)
        variance = 1.0 + (random.random() * 0.02 - 0.01)
        return max(min_wait, base * variance)
    
    def record_wait_result(self, wait_type: str, wait_time_used: float, 
                           was_successful: bool, retry_count: int = 0) -> Tuple[bool, float]:
        if not self.enabled: return False, wait_time_used
        
        if wait_type not in self.history: self.history[wait_type] = deque(maxlen=100)
        self.history[wait_type].append((wait_time_used, was_successful, retry_count))

        current_permanent_wait = self.default_waits.get(wait_type, 0.5)

        if was_successful:
            if retry_count == 0:
                # OPTIMIZATION (Learn Down)
                new_wait = current_permanent_wait * self.success_delta
                self._update_permanent_wait(wait_type, new_wait)
                return False, new_wait
            else:
                # CORRECTION (Learn Up)
                target_time = wait_time_used * 1.05
                weighted_new = (current_permanent_wait * 0.7) + (target_time * 0.3)
                self.logger.info(f"Wait '{wait_type}' adapted UP: {current_permanent_wait:.2f}s -> {weighted_new:.2f}s (Actual: {wait_time_used:.2f}s)")
                self._update_permanent_wait(wait_type, weighted_new)
                return False, weighted_new
        else:
            # FAILURE
            if retry_count < self.max_retries:
                next_temp_wait = wait_time_used * self.retry_expansion
                next_temp_wait = min(next_temp_wait, 15.0)
                return True, next_temp_wait
            else:
                self.logger.debug(f"Operation '{wait_type}' failed max retries. Timing unchanged.")
                return False, current_permanent_wait

    def _update_permanent_wait(self, wait_type: str, new_val: float):
        new_val = max(0.1, min(new_val, 10.0))
        self.default_waits[wait_type] = new_val
        
        if wait_type not in self.convergence_data:
            self.convergence_data[wait_type] = {"baseline": new_val, "stable_count": 0}
            
        baseline = self.convergence_data[wait_type]["baseline"]
        if abs(new_val - baseline) / baseline < self.convergence_margin:
            self.convergence_data[wait_type]["stable_count"] += 1
        else:
            self.convergence_data[wait_type]["baseline"] = new_val
            self.convergence_data[wait_type]["stable_count"] = 0

    def static_wait(self, wait_type: str, min_wait: float = 0.05) -> float:
        """Blind sleep wrapper using optimized timing (No validation)."""
        t = self.get_wait_time(wait_type, min_wait)
        time.sleep(t)
        return t
    
    def print_report(self):
        header = f"{'OPERATION':<35} | {'WAIT':<8} | {'STATUS':<10} | {'SAMPLES':<7} | {'SUCCESS %':<9}"
        sep = "-" * len(header)
        
        self.logger.info("\n" + "="*len(header))
        self.logger.info(f"{'WAIT OPTIMIZATION REPORT':^{len(header)}}")
        self.logger.info("="*len(header))
        self.logger.info(header)
        self.logger.info(sep)

        for key in sorted(self.default_waits.keys()):
            val = self.default_waits[key]
            hist = self.history.get(key, [])
            count = len(hist)
            
            status = "NEW"
            if "buffer" in key:
                status = "CONSTANT"
            elif key in self.convergence_data:
                if self.convergence_data[key]["stable_count"] >= self.stability_threshold:
                    status = "STABLE"
                else:
                    status = "ADAPTING"
            elif count > 0:
                status = "LEARNING"
                
            success_pct = "N/A"
            if count > 0:
                successes = sum(1 for _, s, _ in hist if s)
                pct = (successes / count) * 100
                success_pct = f"{pct:.0f}%"

            self.logger.info(f"{key:<35} | {val:5.2f}s  | {status:<10} | {count:<7} | {success_pct:>9}")

        self.logger.info("="*len(header) + "\n")

wait_optimizer = WaitOptimizer()