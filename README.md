# ark-curser

Python + ADB automation for Arknights base trading posts.

## Features

- Swap designated operators into trading posts right before an order completes ("curse").
- Keep the original high-productivity workers, then swap them back after the order completes and a new order starts ("uncurse").
- Supports multiple trading posts (2, 3, or more depending on your base layout) with a shared event queue.
- Uses drones to finish an order immediately when another trading post's event falls inside the conflict window (`curse_conflict_threshold`).
- Validates the login session after waking, right before the first curse of a close-timer group, and logs in again if the session expired.
- Optionally stays inside the trading post between curse and uncurse (`stay_inside_tp`) instead of re-navigating.
- Collects ready factory products and missed Trading Post orders during long TP idle gaps after a successful uncurse via the base notification bell; when a missed TP order is collected, it rescans all TP timers and rebuilds the schedule from scratch.
- Experiment: when already on a trading post detail page, can jump directly to another trading post via its left-sidebar `01/02/03` tab (`direct_tp_switch`), falling back to the normal base navigation if the switch does not confirm.
- Adaptive wait timing (`utils/adaptive_waits.py`) learns open-loop static/animation delay timings and saves them to `config/adaptive_waits.pkl`. Condition waits (screen loads, selection/deselect/confirm states) are closed-loop polls with no pre-sleep; see `docs/wait-audit.md`.
- Lightweight template-based recognition (timer digits and operator names); no OCR/ML runtime dependency.
- Fast screenshots via automatic `raw_gzip` vs `png` benchmarking, screenshot caching, ROI-hinted template matching, and timer digit-template recognition.

## Limitations

- Developed and tested for level 3 Trading Posts; other levels may not work.
- Coordinates, templates, and UI checks target 1920x1080 (16:9) and the game's dark theme.
- Requires an Android emulator/device with ADB enabled and the game running.

## Prerequisites

- Python 3.10+ (tested locally with Python 3.13)
- ADB/platform-tools:
  `https://developer.android.com/tools/releases/platform-tools`
- Android emulator with resolution set to 1080p (16:9)

## Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/xdhiru/ark-curser
   cd ark-curser
   ```
2. Create and activate a virtual environment:
   ```bash
   python -m venv venv
   ```
   Windows:
   ```bash
   venv\Scripts\activate
   ```
   macOS/Linux:
   ```bash
   source venv/bin/activate
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

## Configuration

Edit `config/settings.yaml` before running. Settings are cached once at startup; restart after changing them.

Important keys:

| Key | Purpose |
| --- | --- |
| `adb_path` | `"adb"` when on `PATH`, or a full path such as `C:/platform-tools/adb.exe` |
| `adb_command_timeout` | Per-command ADB timeout in seconds |
| `device_ip` | Emulator/device address (default BlueStacks `127.0.0.1:5555`) |
| `template_path` | Core templates directory, relative to repo root (`Templates/`) |
| `screencap_method` | `auto`, `raw_gzip`, or `png` |
| `screenshot_cache_seconds` | Screenshot cache lifetime; cache is also cleared on every input |
| `curse_execution_buffer` / `curse_prelay` | Reserved lead time before order completion (defaults 60s + 20s) |
| `uncurse_delay` | Delay after order completion before restoring workers |
| `curse_conflict_threshold` | Time window used for close-timer groups and drone conflicts |
| `stay_inside_tp` | Stay at the cursed TP until uncurse |
| `direct_tp_switch` | Use left-sidebar TP tabs (01/02/03) to switch TPs directly from a TP detail page |
| `tp_direct_switch_timeout` | Max seconds to confirm a direct sidebar TP switch before falling back |
| `factory_collection.enabled` | Enable the low-priority notification collection pass (factory + missed TP orders) |
| `factory_collection.cooldown_seconds` | Minimum time between notification collection passes (default 4 hours) |
| `factory_collection.icon_wait_timeout` | Max seconds to wait for factory/TP notification icons after opening the bell |
| `factory_collection.verify_timeout` | Max seconds to confirm a tapped notification icon disappeared |
| `worker_state.save_file` | Persisted last-known productivity workers per TP (default `config/saved_productivity_workers.json`, ignored by git) |
| `worker_search_max_swipes` | Max worker-list swipes while searching for an operator |
| `currently_testing` | Shortens the curse buffer to 2s for manual testing |

`screen_coordinates` holds the 1080p direct-tap positions, timer/worker regions, category icon positions, and `worker_grid_region`. Do not change coordinates or templates for another resolution/theme without creating matching assets.

## Usage

1. Connect your emulator/device and verify `adb devices` works.
2. Edit `config/settings.yaml` for your setup.
3. Run inside the virtual environment:
   ```bash
   python main.py
   ```

A manual screenshot helper is available for debugging:
```bash
python screenshot.py
```
It uses `adb_path`, `device_ip`, and `screenshot_path` from `config/settings.yaml` and writes `Screenshots/screen.png`.

## Points to Note

1. **Templates and theme**
   - The bot uses the game's dark theme icons. A different theme can break navigation; replace affected templates (for example `Templates/base-icon.png`) or place overrides in `config/user_templates/`.
   - Screenshots and logs are ignored by git.

2. **Adaptive waits**
   - `utils/adaptive_waits.py` contains learned open-loop static/action delay timings only. Closed-loop state waits use `adaptive_wait`/`wait_until` polling (see `docs/wait-audit.md`). If you change fixed UI timings and need a fresh start, delete `config/adaptive_waits.pkl`.

3. **Operator swapping**
   - Worker names/categories are matched with `Templates/char-name-*.png` and `Templates/operator-categories-*-icon.png`.
   - To add an operator: place the name template PNG in `Templates/`, add its category icon if missing, register the `(category, template_name)` tuple in `WorkerConfig.WORKERS` in `tasks/handle_trading_posts.py`, and run the offline tests (they verify every template mapping).
   - Closing the full worker panel uses Android BACK because the panel's top-left back button does not respond.
   - On a trading-post detail page, the bot can switch directly between posts via the sidebar tabs (`01`/`02`/`03`) instead of returning to the base map. If direct switching cannot be confirmed, it falls back to the existing base-navigation route. At startup, base cards are mapped to their physical sidebar tab IDs so each post is tracked correctly.

4. **Timer reading and recognition**
   - Order timers are read by matching `Templates/timer-digit-0..9.png`; operator names use `char-name-*` templates. No OCR/ML runtime is used.
   - Recognition fails safely if a timer or worker name cannot be matched; it does not guess.

5. **Login validation**
   - Validation runs after waking before a curse, never before sleeping and never before uncurse.
   - Close-timer trading posts share one validation; failed validation schedules a retry instead of cursing.

6. **Factory / missed TP order collection**
   - Runs only after a successful UNCURSE when the next queued event is a CURSE and its wake time is more than `curse_conflict_threshold` away (and the cooldown has elapsed).
   - Opens the base notification bell and taps only the matched factory cube icon and/or Trading Post order icon (never arbitrary notification icons or fixed Collect All / Exchange All pill positions), verifying each tapped icon disappears.
   - If a Trading Post order icon was collected, the bot restarts the full TP timer scan (same reset/scan flow as startup): all TP timers and schedule entries are rebuilt from a fresh scan, the collection cooldown is preserved, and validation/action timestamps reset so the next CURSE still performs wake-time login validation.
   - During a TP scan/rescan, if saved productivity workers are known for that TP, the bot opens the worker panel and reads the currently assigned operators. If they are exactly the curse trio (`Proviso`, `Quartz`, `Tequila`), it swaps back the saved productivity workers before scheduling; if the check/restore fails, initialization retries instead of treating curse workers as productivity. Last-known workers are saved to `worker_state.save_file` so the guard also works after a process restart.
   - Leaves the base in its normal overview state by closing the notification panel with the bell button. Factory-only collection does not alter TP validation/action timestamps.

7. **Logs**
   - Logs rotate at startup and are written to `logs/ark_curser.log` (plus numbered backups).
   - Displayed times include seconds, for example `9:41:34 AM`.

## Development and Tests

Run the offline test suite (no emulator or network required):
```bash
python -m unittest discover -s tests -v
```

Syntax check modified files:
```bash
python -m py_compile <file>
```

- `AGENTS.md` describes the repository architecture, critical timing/validation invariants, pitfalls, and pre-push checklist.
- `docs/flow-optimization-notes.md` records observed game navigation and which optimizations were intentionally kept or avoided.
- Be careful when testing against a live emulator: the game state is shared with your normal play session; restore the screen when done.
