# apps/flowgrind/ — Flow Grind notes

Loaded when working under `apps/flowgrind/`. The root CLAUDE.md holds the rules that apply everywhere.

## Sweep timing and the Test Profile page

**One clock per test: the live sweep's profile.** `sweep_profile(mode)` in hardware.py (also `HardwareInterface.sweep_profile`) returns `(time, position)`. Every test (3-way and 4-way lap, no-load drift, pressure gain, leakage) sweeps the same profile, one step per `lap_profile_dt`: from `stroke` it ramps at `lap_rate_far` to ±`lap_null_band`, crosses it at `lap_rate_close`, then ramps to −`stroke`. The live loop keeps to these times (`_keep_to` waits for each step's time before reading). A replayed sweep is timed from the same profile: `profile_times` gives each sim sample the time the live sweep reaches its position (past the stroke it continues at the profile's end speed, so sim files that reach ±17–19 in start before 0 s), and `sim_replay_profile(file, mode)` returns those times. The replay sends each sample at its time divided by `sweep.sim_replay_speed` (1 = real time; 2 = twice as fast; the chart keeps showing profile time). So on the Test Profile page ([apps/flowgrind/profile.py](apps/flowgrind/profile.py)), which draws the live sweep's profile, the measured progress follows it whether the sweep is live or replayed; the sim replay itself is not drawn. Keep it and `start_sweep` on these helpers.

- **The Test Profile page** draws the live sweep's plan like a scope trace: time across, spool position up, the null band (±`lap_null_band`) shaded, ±`stroke` dashed, the plan as a thin black line. It has no picker of its own. The main window's selector chooses the test: `selection_changed` shows the selection's first test, and `prepare_display` switches to each test as it runs. The selector is ignored while a test runs. `_acquire` calls the `track_sweep` hook, which refreshes the page at most every 0.1 s, only while it is in view. `track_measured` (profile.py) draws the measured positions in red over the plan, with a dot at the latest sample and a dotted "now" line at its time, sample n at the n-th time of the profile being run (the sim replay's times when replayed, else the live sweep's). Both sweep loops keep to those times, so the red line follows the plan and the now line moves right as the test runs.

## Adding a test

- **Adding a Flow Grind test takes more than a config.yaml entry.** A new `tests.test_sequence` entry also needs (all in `apps/flowgrind/`):
  - its mode added to `KNOWN_MODES` in config.py
  - a sim CSV in sim/
  - an analysis function in analysis.py
  - a `_handle_*` method and its dispatch in `FlowGrind.analyse`
  - a `Selection` in `SELECTIONS` (flowgrind.py), if it gets its own selector option
  - `result_rows` and `RESULT_TESTS` in results.py
  - `recompute` in backfill.py
  - `CURVE_MODES` in dashboard.py
  - `_PRESSURE_IDS` in flowgrind.py, if it plots pressure

## Domain reference

- **Lap tangents:** each tangent is a linear fit to the points `lap.lap_fit_band` (fractions of `hardware.flow_limit`) above and below the reference flow. The reference is 0 gpm for the 4-way lap and the flat step for the 3-way lap.
- **3-way lap uses the chart method.** Each port (C1 = AB sweep, C2 = CD sweep) is read like the flow-grind charts. A reference line runs through the curve's flat lapped step, which is the median flow of the samples with |x| ≤ `lap.lap_step_window`; with fewer than `lap.lap_step_min_points` samples the step isn't found and no lap is measured. There is a tangent on the sloped side above and below it. Lap = the distance between the tangents along the step line, positive-side edge − negative-side edge: > 0 is overlap, < 0 is underlap.
- **`display.lap_display_shift`:** after the lap is computed on the raw profile, each 3-way sweep is drawn shifted, with its step line, tangents, edge markers and lap label, so that the red (down) edge on the step line lands on (0, 0): dx = −(red edge x), dy = −(step flow). Results don't change.
- **`display.leak_display_zero`:** the leakage sweep is drawn shifted so its lowest point within the stroke sits on 0 gpm; the peak then reads the leakage (peak − lowest) on the flow axis. Results and logs use the measured flow.
- [documents/SOURCES.md](documents/SOURCES.md) indexes the reference material. US5333112 defines the lap method. `documents/TPI_FG.py` and `documents/XYPlotter.py` are the original program the app was refactored from; they are for reference only and the app doesn't import them.
