# Trading post flow observations & optimization opportunities

Recorded while navigating the live emulator (2026-12-26) to capture Rosmontis and Ebenholz name templates.

## Current screen path that works (observed)

1. **Base overview** (Trading Post cards visible)
   - Tap a Trading Post card, e.g. `(223, 591)`.
   - In the current base view this lands directly in the **TP room** (no preview dialog).
2. **TP room** (`tp-entry-arrow` template present at top-right of order panel, ~`(790, 840)`)
   - Tap the arrow -> **Facility overview / order overview** (the screen where `check-if-inside-tp` matches; header matched at `(394, 126)`).
3. **Facility overview (`check-if-inside-tp`)**
   - Shows order timer in the circular timer (e.g. `00:41:02` around `(475..665, 480..555)`).
   - Assigned workers are pinned at bottom-left; tapping the first assigned card (`tp_workers_entry_button`, `[485, 965]`) opens the **full worker selection screen**.
4. **Worker selection screen**
   - Assigned workers are pinned as the first 3 cards (blue outline): row1 col1, row2 col1, row1 col2.
   - The pinned name regions are exactly `productivity_worker_1_region`, `_2_region`, `_3_region`.
   - Category filter icons on right edge (x=1857): vanguard 221, guard 334, defender 447, sniper 559, caster 673, medic 785, supporter 898, specialist 1011.
   - `Deslect All` / `Confirm` are fixed buttons at `(761, 1017)` / `(1653, 1017)`.
   - Android BACK pops layers cleanly: selection -> facility overview -> TP room -> base overview.

## Avoid this path

- Left-side **Operator** button (`70, 430`) in the TP room only opens an "Assigned Operators" drawer.
  It does not open the selection screen and needs an extra tap to dismiss. The current bot correctly
  uses the facility-overview assigned card instead.

## Optimization opportunities

1. **`worker_grid_region` clips the leftmost column**
   - Current region starts at `x=700`, but worker name templates can sit at `x~623` when a card is
     partly clipped/scrolled under the left panel (e.g. Rosmontis template found at `x=623..743`).
   - Widen left edge to ~`590` (right edge ~`1830`, before the right filter strip) so clipped
     first-column names are still matched instead of scrolled past.

2. **Worker search can batch operations**
   - `_select_known_targets` currently does: fresh screenshot -> tap one -> `worker_selection_feedback`
     wait -> fresh screenshot for every remaining target.
   - Selecting a worker does not move the grid. Tap all visible targets found in one screenshot
     back-to-back, then take one screenshot to verify/find remaining targets. Saves a wait +
     ~220-350ms capture per extra target.

3. **Sorting does two clicks every time**
   - `_sort_workers()` taps Trust then Skill, each with a `worker_list_ready` wait.
   - Only the last sort tab should determine ordering; check if a single sort (or none, relying on
     category filter + bounded swipes) is enough and drop the redundant click/wait.

4. **Fixed waits around category switches and worker entry**
   - `_enter_workers_section` waits `pre_workers_click` even though the facility overview is
     already loaded when this is called.
   - `_tap_category` waits `category_filter_switch` before `_select_known_targets` starts.
     Polling the target template directly (with a short guard against old-list frames) avoids this
     full fixed wait.

5. **`reach_base_left_side` swipes unconditionally**
   - It always performs two `swipe_right()` calls + `base_left_side_position` wait after reaching base.
   - The base overview from normal BACK navigation already shows both Trading Post cards on the left
     in the tested layout. Call `find_trading_posts()` first and only swipe if none are visible.

6. **`_enter_trading_post` polling loop is capture-heavy**
   - Tapping a TP card in the current view landed straight in the TP room; the arrow template is at a
     fixed location around `(758, 809)..(823, 872)` (center ~`790, 840`).
   - The loop takes a fresh (~220-350ms) screenshot every 0.1s polling the whole screen up to 1.5s.
     Prefer a single short wait + ROI check (learned ROI already makes the template check ~1ms), or
     direct tap at the arrow coordinate once room state is confirmed; avoid repeated fresh captures.

7. **Timer recognition -> digit templates**
   - Timer text is fixed-font white digits on the dark circle. Digit-template matching over a tight
     region (~`450,450` to `1000,600`, ideally tighter around the circle) avoids OCR latency and
     heavy ML dependencies.

8. **Android BACK as navigation shortcut**
   - BACK works from selection -> facility overview -> room -> base with one keyevent each.
   - Current code already uses `adb_back_key()` for closing the worker panel; the same approach can
     replace back-arrow taps/swipes in `_ensure_inside_tp`/recovery where screen state is known.

9. **State checks are already ROI-fast**
   - `is_inside_tp` / confirm / deselect ROI checks work and are ~1ms; keep using cached frames and
     invalidating cache on input.

## Direct TP switching experiment (2026-12-27)

- The TP detail page (`check-if-inside-tp` present) shows a left sidebar list of the base's trading
  posts as rows `01`, `02`, (`03` with three TPs).
- Tapping another row switches the detail page directly to that TP (title/timer/assigned workers
  update) without leaving to the base overview and re-entering.
- Tab row centers observed at 1920x1080: `01` ~`(90, 318)`, `02` ~`(90, 440)`; `03` estimated at
  `(90, 562)` if a third TP is added. The active row is filled cyan in its left number box
  (`x≈0..95`), which is used to verify the switch.
- Implemented as `direct_tp_switch` / `switch_tp_from_detail()`: used from `_ensure_inside_tp` when
  already on a TP detail page, with the existing base-navigation path as fallback if it cannot
  confirm within `tp_direct_switch_timeout` (3s). Live-tested between `01` ↔ `02`: switch confirmed
  in ~0.55–0.65s after one tab tap (excluding first startup benchmark).
- Callers that benefit automatically: `curse()`, `uncurse()`, `ensure_inside()`,
  `_update_execution_time()`, protocol pre-uncurse entry while `stay_inside_tp` is enabled, and the
  initial multi-TP timer scan in `handle_trading_posts()` (the scan no longer returns to base
  between adjacent TP initializations). This is especially useful when TP timers are within the
  conflict/closeness threshold: after the first TP is droned and uncursed, the next TP is entered
  directly via its sidebar tab.

## Triage: direct optimization vs UI/UX edge-case protection

Applied as direct optimizations:
- **#1 Widen worker grid region**: `worker_grid_region` now starts at `x=590` so clipped first-column
  name labels (e.g. Rosmontis at x=623) are matched.
- **#2 Batch visible worker taps**: `_select_known_targets` taps all visible target templates from
  one screenshot, waits once, then scrolls without extra verification captures.
- **#3 Remove redundant Trust sort click**: `_sort_workers` only clicks the final Skill sort (same
  final ordering, one fewer tap/wait).
- **#7 Timer digit templates**: `read_timer_from_region` matches fixed-font `timer-digit-*.png`
  templates (~3ms) over the tight timer crop; no OCR engine is used.

Kept as-is (protects UI/UX edge cases):
- **#4 Fixed waits** around worker entry / category switching / deselect (transition/animation guards).
- **#5 `reach_base_left_side` swipes** (base pan/zoom/left-side positioning handling).
- **#6 `_enter_trading_post` retry poll** (handles order-ready collection-on-tap and preview-dialog
  variants).
- **#8 Android BACK shortcuts beyond existing worker-panel close** (avoid changing navigation
  semantics/recovery paths).
- **#9 Cached ROI state checks** already in place.

## Factory / notification collection routine (2026-12-29)

- Ready factory products are non-critical because factory storage buffers production, so the routine
  runs once after a successful UNCURSE only when the next queued event is a CURSE with wake time more
  than `CURSE_CLUSTER_WINDOW` away (and a configurable cooldown has elapsed). It never runs after a
  CURSE, after a failed UNCURSE, during a short gap, or inside the wake-validation/curse-prep window.
- The next CURSE's wake-time login validation will clear navigation/stationed state anyway, so doing
  the collection before that sleep does not cost the "stay inside TP" optimization.
- Flow: reach normal base overview -> match/tap top-right bell (`base-notification-bell`) -> wait for
  dark bottom notification strip -> match bottom factory cube icon (`notification-factory-ready`) ->
  tap it and require it gone in two fresh frames -> re-detect the Trading Post order icon
  (`notification-tp-order-ready`) on a new frame because removing the factory entry can shift icons ->
  tap it if present and require it gone in two fresh frames -> close the panel by tapping the fixed
  bell button. Template search is over the whole bottom strip, so other notification icons do not
  shift either icon out of a fixed x-position assumption.
- If a Trading Post order icon was collected, `initiate_cursing_protocol()` returns a restart request
  to `handle_trading_posts()`, which resets state, rescans every TP timer from base-left, and rebuilds
  the queue exactly like startup. This picks the bot back up after a missed order/cycle. The rescan
  preserves only `_last_factory_collection_time`; validation/action timestamps reset to 0 so the next
  CURSE still performs wake-time login validation. If a restart rescan fails, it attempts session
  validation and retries every 5s instead of exiting the process.
- Live-verified at 1920x1080 dark theme with both entries visible together: the factory tap (with a
  retry) and the shifted TP order tap both cleared their notification entries, all factory/TP ready
  badges disappeared, and the base returned to normal overview. A subsequent live rescan read both
  TP timers and queued their next curses (`TP 2` ~36m, `TP 1` ~2h), then restored the base overview.
- Worker recovery guard: on every TP scan/rescan, if a saved productivity-worker list exists for that
  TP, the bot opens the operator panel, reads the three pinned assigned workers, and compares them to
  the curse trio. If they match, it deselects, selects the saved productivity workers, confirms, and
  re-reads the order timer before scheduling. If they do not match, it closes the panel with BACK and
  keeps the current workers. If reading/restoring fails, initialization retries and clears any stale
  timer so curse workers are never silently treated as productivity workers. Last-known productivity
  workers are persisted to `config/saved_productivity_workers.json` (ignored by git) and updated
  whenever they are saved during curse prep, so the guard also works after a process restart.
