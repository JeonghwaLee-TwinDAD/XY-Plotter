# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

The repo is a framework for XY-plotter test stands, `xyplotter/`, plus the applications built on it under `apps/`. The only application so far is Flow Grind (`apps/flowgrind/`).

Flow Grind is a Windows test-stand app for flow-grinding spool valves. It sweeps the spool, reads an NI-DAQmx PXIe-4300, plots flow or pressure against spool position live in a matplotlib window, runs the analysis for each test, annotates the plot and logs to CSV. The tests are 3-way lap (C1 and C2), 4-way lap, no-load drift, pressure gain and leakage. The README covers install and usage.

## Commands

```powershell
python main.py                                                  # opens the window (S/N auto-generated unless auto_serial_number is false); Run = F8
python backfill.py [--log-dir DIR] [--test-stand NAME] [--dry-run]
python dashboard.py [--log-dir DIR] [--out FILE]
```

- The top-level main.py, backfill.py and dashboard.py are thin wrappers kept so the old commands still work. The code is in `apps/flowgrind/`, and `python -m apps.flowgrind`, `-m apps.flowgrind.backfill` and `-m apps.flowgrind.dashboard` run the same things. Run them from the repo root: the packages are imported from there.

- **On this development PC the app runs on the system Python**, `%LOCALAPPDATA%\Programs\Python\Python315\python.exe` (Python 3.15, the `python` on PATH, packages from pip). There is no conda install and no `.venv` here, and the VS Code workspace uses the system environment manager (.vscode/settings.json). It has numpy, matplotlib, PyQt6, scipy, pandas, pyyaml and nidaqmx.
- **The package list is [environment.yml](environment.yml).** A new dependency goes there, and is installed with pip into the Python that runs the app. Other machines can still build the conda env from it (`conda env create -f environment.yml`, then `conda activate xy-plotter`), as the README describes.
- **PyQt6 must be installed.** Without it matplotlib silently falls back to Tk: the toolbar moves to the bottom, the dock pane divider can't be dragged and the chart has no tooltips. Qt is the backend the app is designed and tested for; Tk is only the fallback. Check with `python -c "import matplotlib.pyplot, matplotlib; print(matplotlib.get_backend())"` (expect `qtagg`). Test changes to the window or pane in the same Python the user runs.
- Logs go to `C:\_Data_Log\` by default. During development, point them at a scratch folder first: `$env:FLOW_GRIND_DATALOG_PATH = "<folder>"`.
- The repo has no test suite, linter config or build spec.
- xyplotter/daq.py imports `nidaqmx` unconditionally, so the package must be installed even when the app runs fully simulated.
- `xyplotter.daq.resolve_resource` finds sim files relative to `apps/flowgrind/`, then the exe's folder, `sys._MEIPASS` and the working folder. A PyInstaller build must bundle `apps/flowgrind/sim/`, and must ship `config.yaml` (bundled, or next to the exe so it can be edited on the stand); without it the app won't start.

## Configuration

- **One YAML per application.** Every Flow Grind setting lives in [apps/flowgrind/config.yaml](apps/flowgrind/config.yaml): hardware, DAQ, sweep timing, part identity, display, logging, limits, lap fits and the test sequence. [apps/flowgrind/config.py](apps/flowgrind/config.py) holds no values: it has one frozen dataclass per YAML section (`Hardware`, `Limits`, …) with the same key names and each key's type, and `Config`, which holds the sections. It loads the YAML at import through the framework's loader ([xyplotter/config.py](xyplotter/config.py)) into one object, `config`. The code uses the YAML's own names: `from .config import config`, then `config.limits.leakage_max`. The `daq:` section's class is the framework's `Daq`.
- **Loading is strict.** A missing file, a missing or unknown key or section, or a wrong value stops the app at import with every problem listed. Values are also range-checked: counts and delays > 0, `lap_fit_band` low < high, test IDs unique, `mode` one of `KNOWN_MODES`, and `datalog_ids`/`window_*_ids` only naming tests in `test_sequence`. A new setting needs a key in config.yaml and one line in its section's class in config.py. The field's type sets the check (`bool`, `int`, `float`, `str`, or `PosInt`, `PosFloat`, `Band`, `XYScale`, `TestIds`, `TestSequence` from xyplotter/config.py). A new kind of value needs a type there and a case in `check_value`.
- **Where it is read from**, first found wins: `FLOW_GRIND_CONFIG` (a path), then config.yaml next to the exe, in `apps/flowgrind/`, or bundled in the exe. Sim file paths in it (`sim/...`) are relative to `apps/flowgrind/`. During development, point `FLOW_GRIND_CONFIG` at a copy so tests don't edit the real file. `FLOW_GRIND_DATALOG_PATH` still overrides `datalog_path`.
- `parse_yaml_config(text)` in config.py checks YAML text without applying it. The Configuration page uses it before saving. The app reads config.yaml only at startup, so saved changes apply on the next start.
- PyYAML is a dependency, listed in environment.yml.

## Running without hardware

Two switches in config.yaml (`hardware:`) control this:
- `simulation: true`: no DAQ task is created, and idle readouts show zeros.
- `simulate_sweeps: true` (the default): test sweeps replay `apps/flowgrind/sim/*.csv`. When it is on, the live DAQ is used only for idle readouts between tests.

`HardwareInterface.replays_sweeps` is also true when the DAQ task failed to start, so the app keeps working without hardware. The live-sweep path is a stub: `set_valve_mode` only sleeps, and the motion-controller call in `start_sweep` is commented out.

**One clock per test: the live sweep's profile.** `sweep_profile(mode)` in hardware.py (also `HardwareInterface.sweep_profile`) returns `(time, position)`. The lap tests ramp at `lap_rate_far` to ±`lap_null_band`, cross it at `lap_rate_close`, then ramp to −`stroke`; the other tests are a linear `stroke` → −`stroke` sweep of `sweep_steps` steps, one per `sweep_step_delay`. The live loop keeps to these times (`_keep_to` waits for each step's time before reading). A replayed sweep is timed from the same profile: `profile_times` gives each sim sample the time the live sweep reaches its position (past the stroke it continues at the profile's end speed, so sim files that reach ±17–19 in start before 0 s), and `sim_replay_profile(file, mode)` returns those times. The replay sends each sample at its time divided by `sweep.sim_replay_speed` (1 = real time; 2 = twice as fast; the chart keeps showing profile time). So on the Test Profile page ([apps/flowgrind/profile.py](apps/flowgrind/profile.py)) the live sweep, the sim replay and the measured progress all line up. Keep it and `start_sweep` on these helpers.

## Architecture

**Framework (`xyplotter/`)** — knows nothing about Flow Grind:
- [window.py](xyplotter/window.py): `PlotWindow(spec)`, the live window an `XYPlotter` owns as `self.window`. A `PlotSpec` gives the title, the X axis and the left and right Y axes (`AxisSpec`: name, unit, half range, indicator card label, format, color), which series plot on the left axis, `autoscale`, the right-axis guide levels, quadrant labels and the header marker.
- [plotter.py](xyplotter/plotter.py): `XYPlotter`, the parent class of every application (`class FlowGrind(XYPlotter)`), which runs the tests; `Selection` (selector option: name, test IDs, tag colors, `show_steps`); `Dropdown` (the selector); the `Hardware` protocol (`connect`, `disconnect`, `is_connected`, `replays_sweeps`, `status_detail`, `read_idle`, `start_sweep`).
- [daq.py](xyplotter/daq.py): `AnalogInput` (NI-DAQmx continuous task, mean of the latest samples) and sim-file helpers.
- [datalog.py](xyplotter/datalog.py): `DataLogger(log_dir, column_names)` (raw log), `ResultsLog(path, rows_for)` and `make_rows` (results.csv), log-name parsing and loading.
- [config.py](xyplotter/config.py): the strict YAML loader and `TestStep`.
- [dock_pane.py](xyplotter/dock_pane.py): `DockPane(fig, pages)` (`toggle`, `is_open`), the foldable pane at the window's right, one tab per `Page`.
- [chart_page.py](xyplotter/chart_page.py): `ChartPage(title, draw, track)` (`select`, `refresh`), and [config_page.py](xyplotter/config_page.py): `ConfigPage(path, check, default_text)`, the pages an app can put in the pane.

**Flow Grind (`apps/flowgrind/`)**: [app.py](apps/flowgrind/app.py) → `FlowGrind` ([flowgrind.py](apps/flowgrind/flowgrind.py), a child class of `XYPlotter`), which uses `HardwareInterface` ([hardware.py](apps/flowgrind/hardware.py)), the pure functions in [analysis.py](apps/flowgrind/analysis.py), its results.csv rows ([results.py](apps/flowgrind/results.py)) and the Test Profile chart ([profile.py](apps/flowgrind/profile.py)).

- **The framework knows nothing about tests.** No modes, limits, part numbers or Flow Grind names belong in `xyplotter/`. An application supplies them: a `PlotSpec`, the `Selection`s, a `Hardware`, `rows_for`, and the hooks `analyse(test_id, mode, data_xy) -> str` (required), `prepare_display`, `track_sweep`, `reset_run_display`, `selection_changed` and `pane_pages`. `XYPlotter` and its child classes drive the window only through its public API: `get_series_xy`, `add_overlay_series(name, ..., owner=test_id)`, `add_annotation`, `set_display_offset`, `zero_series_live`, `arrange_annotations` and the host hooks (`idle_reader`, `is_channels_ready`, `hardware_detail`, `series_labels`, `on_toggle_pane`, `set_pane_open`). Keep test-specific drawing in FlowGrind's `_handle_*` methods, and use `self.annotate` and `self.log_result` there.
- **A new application** goes in `apps/<name>/` with its own config.yaml/config.py, hardware, analysis, results rows and an `XYPlotter` child class, and its own entry point. It should not import from another application.
- **The lifecycle follows the original LabVIEW/TestStand convention** (in `XYPlotter`): `startup()` connects the hardware, then `preUUT()` sets the S/N. With `auto_serial_number: true` it is generated as `SN{YYYYMMDDHHMMSS}`, which has no `_` so the raw log name still parses; otherwise it is read from stdin. Each Run click calls `execute(test_id)` for every test in the selected group. `postUUT()` runs on window close: it flushes results and writes the raw log. `main()`'s `finally` calls `release()`, so the DAQ task is always closed.
- **Threading is producer/consumer.** `start_sweep` runs on a daemon thread and puts `(series_id, x, y, left, right)` tuples on `window.data_queue` (for Flow Grind left = pressure, right = flow; NaN for a channel the sim file lacks). The GUI timer (`_update_plot`) drains the queue and redraws only when the figure is stale. Meanwhile `XYPlotter._acquire` spins `window.wait()` on the GUI thread until the sweep thread ends and the queue is empty. Never touch matplotlib artists from the sweep thread. `_update_plot` swallows exceptions so the timer can't die, so look for `[Plotter] _update_plot frame failed` in the console.
- **`test_id` is the series ID everywhere.** It is the `tests.test_sequence` key, the window's series key and the datalog column source. Series 3 (NoLoad) and 4 (PG) plot on the left (pressure) axis, `window.ax` (`_PRESSURE_IDS` in apps/flowgrind/flowgrind.py, passed as `PlotSpec.left_series_ids`); all others plot on the right (flow) axis, `window.right_ax`.
- **Selector groups** are the `SELECTIONS` in apps/flowgrind/flowgrind.py. "All Sequence" runs `tests.window_2_ids` (2–5) and does *not* include the 3-way tests. "3-Way Lap" runs `tests.window_1_ids` (0, 1). "All Sequence" has `show_steps`, so while it runs the selector shows the name of the first other option that holds the current test. Each Run clears the plot, so `XYPlotter` copies curves into `_run_curves` before clearing. That way the raw log holds every test from the session.
- **Axis scaling follows `autoscale`** (config.yaml `display:`, currently false; `PlotSpec.autoscale`). When it is false, the axes stay fixed at each `AxisSpec.half_range`: ±`stroke`, ±`supply_pressure` and ±`flow_limit`, and `_autoscale` does nothing. Curves past those ranges are clipped: the No Load, PG and Leak sim files reach about ±17–19 in against a stroke of 10. When it is true, every axis fits what is drawn (after new samples, overlays and display shifts), and each Run starts again from the config ranges (`_show_default_view`). Any line on `ax` or `right_ax` counts toward the limits, so a static guide must not be a line: the fit-band guides (±`lap_fit_band` × `flow_limit`, `PlotSpec.right_guides`) are minor gridlines for that reason.
- **The widget row above the graph** is pixel-pinned (`_pin` and its helpers), so it holds its layout on resize: the X, left and right indicator cards (Spool Pos., Zero, Pressure and Flow for Flow Grind) on the left; the test selector (a dropdown), Start and the dock pane's arrow button on the right. The selector and Start are pinned in `XYPlotter._make_window`. At a 1000 px window the left row ends at 630 px and the selector starts at 642 px, so widen anything there with care. The graph's startup size (1000 × 500 px) is its minimum (`_keep_min_size` in window.py), so the window can't be resized smaller than it opens (in Tk it is applied once the window is on screen, as `root.minsize`); with the dock pane unfolded the minimum width is the graph plus the pane, whose chart is at least 360 × 280 px.
- **The dock pane** ([xyplotter/dock_pane.py](xyplotter/dock_pane.py)) is folded at start. The arrow button (`<<` unfolds, `>>` folds) calls `on_toggle_pane` → `XYPlotter._toggle_pane`, also while a test runs. Unfolding widens the window by the pane's width, as far as its own monitor allows (moving and widening in one step, so it never hangs past the edge and gets moved to another screen), so the graph and its widget row keep their size; folding takes the pane's current width off again, so the graph keeps its width even after resizes or a divider drag. Folding while maximized takes it off when the window is restored. On a window resize or maximize the pane keeps its share of the width (at least 400 px), so graph and pane grow in proportion; dragging the divider (Qt) changes the share. Keyboard focus goes back to the main canvas so F8 keeps working. Qt uses a `QDockWidget`; Tk uses a frame packed right of the canvas. The pages are the app's `pane_pages()`: Test Profile and Configuration for Flow Grind. The pages line up with the main graph's plot area, in Qt and in Tk: `DockPane(..., guide_ax=window.ax)` calls each page's optional `align(guide)` at once on every resize (also during a live drag), divider drag and tab change; `guide()` gives the main plot area's current (top, bottom) in window px, worked out from the canvas widget's geometry so it is right whichever widget is resized first, and pages call it again whenever they lay themselves out. The Test Profile's plot box gets the same top and bottom as the main axes (its title sits in the gap above; point counts are in the legend, and in Qt the detail lines are the chart's tooltip), and the Configuration editor spans the same height, with its message and buttons in the room below. The Configuration page validates with `parse_yaml_config` before saving. Unsaved edits survive folding, and closing the main window with unsaved edits asks first (`Page.can_close`).
- **The Test Profile page has no picker of its own.** The main window's selector chooses the test: `selection_changed` shows the selection's first test, and `prepare_display` switches to each test as it runs. The selector is ignored while a test runs. `_acquire` calls the `track_sweep` hook, which refreshes the page at most every 0.1 s, only while it is in view. `track_measured` (profile.py) draws the measured positions in red, sample n at the n-th time of the profile being run (the sim replay's times when replayed, else the live sweep's). Both sweep loops keep to those times, so the red line follows the curves as the test runs.
- **Display shifts never change data.** `display.lap_display_shift` and `display.leak_display_zero` move only the drawn artists, via `set_display_offset` and `zero_series_live`. `series_data`, the analysis results and both logs use the raw measured values. Keep that separation.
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

## Logs and their compatibility constraints

- **One run is one S/N session.** Its `run_id` is the raw log's file name, `{P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv`, fixed when the first result is logged. Rows are appended to `results.csv` as each test finishes. The raw log is written once, in `postUUT`.
- **Raw log columns** are `{mode}_X` and `{mode}_Y`, ordered by `logging.datalog_ids` (config.yaml `logging.datalog_ids`; `DataLogger`'s `column_names` keeps that order). The 3-way tests come last so older logs keep their column positions. Don't reorder them.
- **`results.csv` is long format**, with one row per measured value. `append_result_rows` refuses a file whose header differs from `RESULT_COLUMNS`, so a new test must add rows, not columns. The dashboard groups by the `RESULT_TESTS` names, so keep them stable.
- If `results.csv` is locked (for example, open in Excel), `ResultsLog` keeps the rows pending and retries.
- **The PG limit is logged as `limits.pressure_gain_min / 1000`** in psi/thou. The app compares against `limits.pressure_gain_min` before converting units; see the comment in `result_rows` (apps/flowgrind/results.py).
- **backfill.py** recomputes results for older raw logs using the same analysis.py functions, and writes `source="recomputed"`. It marks `simulated=True` when a curve matches a sim file or duplicates another log.
- **dashboard.py** fills the `__DASHBOARD_DATA__` JSON slot in [dashboard_template.html](apps/flowgrind/dashboard_template.html). The output must stay a single offline file that loads nothing from the network.

## Domain reference

- **Lap tangents:** each tangent is a linear fit to the points `lap.lap_fit_band` (fractions of `hardware.flow_limit`) above and below the reference flow. The reference is 0 gpm for the 4-way lap and the flat step for the 3-way lap.
- **3-way lap uses the chart method.** Each port (C1 = AB sweep, C2 = CD sweep) is read like the flow-grind charts. A reference line runs through the curve's flat lapped step, which is the median flow of the samples with |x| ≤ `lap.lap_step_window`; with fewer than `lap.lap_step_min_points` samples the step isn't found and no lap is measured. There is a tangent on the sloped side above and below it. Lap = the distance between the tangents along the step line, positive-side edge − negative-side edge: > 0 is overlap, < 0 is underlap.
- **`display.lap_display_shift`:** after the lap is computed on the raw profile, each 3-way sweep is drawn shifted, with its step line, tangents, edge markers and lap label, so that the red (down) edge on the step line lands on (0, 0): dx = −(red edge x), dy = −(step flow). Results don't change.
- **`display.leak_display_zero`:** the leakage sweep is drawn shifted so its lowest point within the stroke sits on 0 gpm; the peak then reads the leakage (peak − lowest) on the flow axis. Results and logs use the measured flow.
- [documents/SOURCES.md](documents/SOURCES.md) indexes the reference material. US5333112 defines the lap method. `documents/TPI_FG.py` and `documents/XYPlotter.py` are the original program the app was refactored from; they are for reference only and the app doesn't import them.

## Agent skills

### Issue tracker

Issues and specs live as GitHub issues in `JeonghwaLee-TwinDAD/XY-Plotter`, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
