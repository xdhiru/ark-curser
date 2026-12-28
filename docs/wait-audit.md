# Wait Audit

Timing is split into two deliberate categories so we do not blind-sleep through
state changes (or learn useless timings for them).

## 1. Closed-loop condition waits (no learned/pre-sleep delay)

Use `adaptive_wait(name, validator, timeout, retry_action=..., retry_interval=...)`
or `wait_until(validator, timeout)` when the end state can be observed on screen.
They poll immediately, poll the current cached screenshot (refreshed within the short screenshot cache TTL), and stop as soon as
the validator passes. The `name` is only for logging/warnings; it is NOT stored
in `WaitOptimizer.default_waits` and does not record learned timings.

| Name / call | Condition | Timeout | Retry behavior |
|---|---|---|---|
| `base_transition` | base overview visible after tapping Base | 15s | caller retries nav |
| `base_overview_load` | base overview opened | 20s | returns False |
| `tp_interior_load` | inside trading post template | 10s | entry loop retries |
| `tp_workers_section_load` | worker panel open | 8s | returns False |
| `worker_selection_feedback` | selected card(s) show cyan border | `worker_selection_timeout` (1.5s) | re-tap unconfirmed cards up to `worker_selection_max_attempts` (3) |
| `worker_deselect_all` | no card shows selection border | `worker_deselect_timeout` (4s) | re-tap Deselect All every `worker_deselect_retap_interval` (0.8s) |
| `worker_confirmation_dialog` | worker panel closes | `worker_confirmation_timeout` (20s) | re-tap Confirm every `worker_confirmation_retap_interval` (2s) |
| `drone_animation` | `tp-order-ready-to-deliver` appears | 12s | returns False |
| notification collection | notification panel opens/closes, factory/TP icon appears, tapped icon absent in two fresh frames | 3s panel/icon wait; `verify_timeout` (8s) per tap attempt | bounded tap retries; never sleeps toward the next TP event; TP collection requests a full rescan |
| `login_sequence` | home screen appears after login | 60s | returns False |
| screen polls in `reach_home_screen`, `find_trading_posts`, `wait_for_template`, worker-panel BACK close | screen/template state | loop deadline | no blind sleep before poll |

`reach_home_screen()` also waits through loading/unknown frames and only re-taps
BACK when the same screen persists for 2.5s; this is intentionally tolerant of
slow transitions/network latency.

## 2. Open-loop static waits (learned/configured in `WaitOptimizer`)

These are genuine blind actions where no state change is observable or where a
fixed UI/animation settle guard is deliberately retained. They are listed in
`WaitOptimizer._get_initial_defaults()` and saved in `config/adaptive_waits.pkl`.

| Key | Initial | Purpose |
|---|---:|---|
| `nav_back_click` | 0.5s | action retry pre-click delay |
| `base_left_side_position` | 0.5s | base view settle after left swipes |
| `pre_workers_click` | 0.5s | facility overview -> worker entry settle guard |
| `worker_list_ready` | 0.15s | sort reorder settle guard |
| `category_filter_switch` | 0.15s | category filter re-render settle guard |
| `drone_interface_load` | 0.25s | drone max/confirm action retry delay |
| `order_collection_animation` | 1.0s | order collect/drone animation guard |
| `swipe_completion` | 0.2s | gesture settle |
| `slow_swipe_completion` | 0.2s | slow scroll gesture settle |
| `template_click` | 0.2s | default click retry delay |
| `region_click` | 0.25s | region click retry delay |
| `retry_delay` | 0.5s | generic retry pause |
| `screen_transition` | 0.35s | back-navigation settle guard |
| `inbox_open_click` | 0.3s | inbox click retry delay |
| `server_check_delay` | 2.5s | inbox server-check wait after opening |
| `error_confirm_click` | 1.0s | login popup confirm click retry delay |
| `login_start_click` | 7.0s | login start click retry delay |
| `post_click_wait` | 0.3s | post-click settle |
| `post_region_click` | 0.3s | post-region-click settle |
| `post_template_find` | 0.2s | post template-find settle |
| `post_navigation` | 0.5s | post-navigation settle |

Removed from the static table (were closed-loop or unused):
`base_transition`, `base_overview_load`, `tp_interior_load`,
`tp_workers_section_load`, `worker_selection_feedback`, `worker_deselect_all`,
`worker_confirmation_dialog`, `drone_animation`, `login_sequence`,
`tp_entry_dialog`, `order_check`, `template_check_interval`,
`pre_template_search`, `timer_read_delay`.

Loading an older `adaptive_waits.pkl` ignores keys not present in the static
defaults so stale closed-loop values do not leak back in.

## Why this matters

`adaptive_wait` no longer pre-sleeps a learned delay. Previously a low learned
value could make the first validator check happen before UI selection registered,
and a single dropped tap was never retried. Selection state (cyan card border)
and Deselect All state are now verified from screenshots, with bounded re-taps.
If a worker still fails to select, the routine aborts and closes the panel with
BACK before confirm, instead of saving a wrong/partial assignment.
