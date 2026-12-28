# AGENTS.md

Guidance for coding agents working in this repository.

## Project overview

`ark-curser` is a Python + ADB automation bot for Arknights base trading posts. It:
- Reads trading-post order timers via ADB screenshots.
- Schedules "curse" events before orders complete, swapping in designated operators.
- Restores the original productivity workers shortly after the order completes ("uncurse").
- Supports multiple trading posts, close-timer conflict handling with drones, and login-session validation.

Target environment: Android emulator at **1920x1080 (16:9)** with the game's **dark theme** UI. Coordinates and template assets are tied to that resolution/theme.

## Setup and commands

- Python 3.13 is used locally; a virtualenv is expected at `venv/`.
- Install dependencies: `pip install -r requirements.txt`
- Run bot: `python main.py` (Windows local: `.\venv\Scripts\python.exe main.py`)
- Debug screenshot helper: `python screenshot.py` (writes `Screenshots/screen.png`)
- Syntax check modified files: `python -m py_compile <file>`
- Run offline tests: `python -m unittest discover -s tests -v` (sets `ARK_CURSER_TEST_MODE=1`, which makes `utils/logger.py` skip log rotation/file writes and quiet console logging). Prefer offline/fake-clock tests for protocol/timing changes; if touching a live emulator, state is shared with the user's game session and must be restored afterward.

`config/settings.yaml` is loaded once and cached by `utils/config_loader.py`; restart the process after editing it.

## Repository map

- `main.py` — startup: verifies ADB device, starts `handle_trading_posts()`.
- `tasks/handle_trading_posts.py` — core domain:
  - `WorkerConfig`: known operators (`category`, `char-name-*` template) and `CURSE_WORKERS = ('Proviso', 'Quartz', 'Tequila')`.
  - `TradingPost`: navigation/entry, timer reading, saving/selecting workers, `curse()` / `uncurse()`, drones, order collection.
  - `initiate_cursing_protocol()`: event heap + wake/sleep scheduling and login validation.
  - `handle_trading_posts()`: scans trading posts and starts the protocol.
- `tasks/navigation.py` — screen-state checks, login flow, base/trading-post navigation, screen description/recovery, template/text search helpers.
- `utils/adb.py` — ADB device connection, screenshot capture methods (`png` / `raw_gzip`, selected by benchmark in `auto` mode), in-memory screenshot cache, tap/swipe/back input, cache invalidation on every input.
- `utils/vision.py` — template loading/caching, ROI hints, greedy peak matching, grayscale cache, template search helpers.
- `utils/ocr.py` — template-based timer digit recognizer (`Templates/timer-digit-0..9.png`); no OCR/ML runtime dependency.
- `utils/click_helper.py` — `static_wait`, `adaptive_wait`, `wait_until`, template/region click retry helpers.
- `utils/adaptive_waits.py` — singleton `wait_optimizer`; learned/static wait timings saved to `config/adaptive_waits.pkl` (ignored by git).
- `utils/time_helper.py` — IST formatted timestamps (with seconds) and remaining-time strings.
- `utils/logger.py`, `utils/config_loader.py`, `utils/stability.py` — logging (supports `ARK_CURSER_TEST_MODE=1`), YAML config, motion checks.
- `Templates/` — core UI/operator templates (directory configured by `template_path`); `config/user_templates/` overrides core templates at runtime.
- `tests/` — offline `unittest` suite (config, timer digit recognition, protocol scheduling with fake clock, time formatting, vision, worker template coverage).
- `docs/flow-optimization-notes.md` — notes on observed game navigation and which optimizations were intentionally kept/avoided.
- `docs/wait-audit.md` — which waits are closed-loop condition polls vs open-loop static delays.
- `README.md`, `AGENTS.md`, `project_structure.txt` — user docs, agent guide, and project tree.

## Critical behavior and invariants

Do not break these without explicit user direction and testing:

1. **Reserved swap lead time**: `curse_execution_buffer` (60s) + `curse_prelay` (20s) is intentional (total 80s before order completion). A curse event is scheduled at `execution_time - curse_prelay`; the protocol wakes at `task_time - curse_execution_buffer` (lead time = buffer + prelay). Do not shrink these defaults further without explicit user direction.
2. **Wake-time login validation**:
   - Sleep until wake time first; validate **after waking, before a CURSE**, never before sleeping.
   - Validation runs only for CURSE events and only when there was a real idle gap since the last validation/action (`> CURSE_CLUSTER_WINDOW`).
   - Close-timer TP events within `CURSE_CLUSTER_WINDOW` share one validation; UNCURSE never triggers idle validation.
   - If validation fails, schedule a curse retry and do not curse.
   - Validation leaves the bot at home/inbox, so update validation/stationed state (`_stationed_tp_id = None`).
3. **Close-timer conflict / drones**: `_has_conflict()` checks another TP's queued event within `CURSE_CLUSTER_WINDOW`; conflicting curses use `curse(use_drones=True)`. Preserve the fallback if drone order collection fails.
4. **Stay inside TP**: with `stay_inside_tp: true`, the bot stays at the cursed TP between curse and uncurse. `_stationed_tp_id` is class-level and must match the exact `TradingPost.id`.
5. **Fail safe on worker reading**: if productivity workers cannot be identified/saved, abort the curse before changing workers; if saved workers are unavailable, abort uncurse rather than clearing the post. During TP scan/rescan, if saved productivity workers exist for a TP and the currently assigned workers are exactly `CURSE_WORKERS`, restore the saved productivity workers before scheduling (open worker panel, verify assigned operators, swap back, re-read timer); if the guard fails, retry initialization rather than treating curse workers as productivity.
6. **Retries/recovery**: failed curse/uncurse events are rescheduled; the protocol has exception recovery. Don't silently drop events.
7. **Screen-state safety**: the game can take time to load transitions (including network latency). Do not act on frames until the expected state is stable; avoid force-fresh screenshot loops and polling without a loading/settle guard. Keep fixed waits where they protect UI animations/edge cases (see note #4 in `docs/flow-optimization-notes.md`).
8. **Timer/formatting**: log times display seconds, e.g. `9:41:34 AM`; timer reading validates HH:MM:SS ranges and rejects `00:00:00`/invalid values. Timer recognition uses digit-template matching only.
9. **Worker template contract**: every `WorkerConfig.WORKERS` entry is `'Name': (category, 'char-name-template')`. The category must have `Templates/operator-categories-<category>-icon.png` and `config/settings.yaml` coordinates; every `Templates/char-name-*.png` should be registered. To add a worker: add template PNG in `Templates/`, add category icon if missing, add entry in `WorkerConfig.WORKERS`, and verify with a template/worker mapping check.

## Configuration notes

- `adb_path` defaults to portable `"adb"`; users can set a full path in `config/settings.yaml`.
- `template_path` configures the core templates directory (`Templates/` by default) and is honored by `utils/vision.py`.
- Fixed-position buttons use direct taps via `screen_coordinates` in `config/settings.yaml`; dynamic elements use template matching.
- `worker_grid_region` left edge must stay at/before `~590` so partially clipped first-column names (e.g. `x~623`) match; right edge stops before the category sidebar.
- `screencap_method: auto` benchmarks `raw_gzip` vs `png` once and picks fastest; cache TTL is short and cleared on any tap/swipe/back.
- Recognition uses templates only (no OCR/ML runtime); keep it dependency-light and fast on CPU-only machines.
- `adaptive_waits.save_file` (default `config/adaptive_waits.pkl`) stores learned open-loop timings; delete it to reset. `worker_state.save_file` (default `config/saved_productivity_workers.json`) stores last-known productivity workers per TP for the scan/rescan worker guard; delete it to forget them. Both runtime files are ignored by git.
- `logging.backup_count` controls log rotation (`logs/ark_curser.log`).
- `currently_testing: true` shortens `CURSE_EXECUTION_BUFFER` to 2s — use only for manual testing, not production.

## Code style / change guidelines

- Match existing module patterns (typing, logger usage, config lookups, helper functions).
- Prefer reusing the cached screenshot and ROI-restricted template matching (`utils/vision.py`) over full-screen matching/new captures.
- Invalidate screenshot cache through input helpers; never cache stale frames across inputs.
- Keep logging informative and use `get_ist_time_and_remaining()` for displayed times.
- Keep Windows and POSIX path/runtime compatibility in mind; `adb_path` and `device_ip` are config values.
- Do not modify `Templates/` or coordinate mappings without live visual verification at 1920x1080 dark theme.
- Keep commits narrowly scoped and explain verification performed.

## Known common pitfalls

- `reach_base_left_side()` swipes and layout assumptions are deliberate; test live layouts before changing.
- `reach_home_screen()` intentionally waits out slow transitions/login network latency; fast transitions can otherwise misclassify screens.
- Timer reading is template-based over a tight crop; keep it that way and do not add heavy OCR/ML dependencies to the hot path.
- Worker panel top-left back button does not close it; use Android BACK (`adb_back_key`) when appropriate.
- Direct TP switching (`switch_tp_from_detail`) uses sidebar tabs and waits for the target header ID + a fresh template-readable timer before returning; it falls back to base navigation if unconfirmed. Base-card to sidebar-tab ID mapping is resolved on startup.
- After worker confirmation, `_confirm_workers()` waits for both panel closure and the TP interior template to avoid transition-frame misclassification.
- `find_best_match()` / ROI hints assume templates are loaded from `Templates/` or `config/user_templates/`; missing templates are logged/tracked as missing.

## Pre-push checklist

1. Run `python -m unittest discover -s tests -v` and keep all tests passing (add tests for changed behavior).
2. Run `python -m py_compile` on all modified Python files.
3. Verify `WorkerConfig.WORKERS` ↔ `Templates/char-name-*.png` mapping if worker templates changed.
4. Check `git status` — do not commit `logs/`, `Screenshots/`, `config/adaptive_waits.pkl`, or machine-specific scratch files.
5. If live emulator verification was needed, restore the game screen and report what was touched.
