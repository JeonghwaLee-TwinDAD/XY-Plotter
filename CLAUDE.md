# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

The repo is a framework for XY-plotter test stands, `xyplotter/`, plus the applications built on it under `apps/`. The only application so far is Flow Grind (`apps/flowgrind/`).

Flow Grind is a Windows test-stand app for flow-grinding spool valves. It sweeps the spool, reads an NI-DAQmx PXIe-4300, plots flow or pressure against spool position live in a matplotlib window, runs the analysis for each test, annotates the plot and logs to CSV. The tests are 3-way lap (C1 and C2), 4-way lap, no-load drift, pressure gain and leakage. The README covers install and usage.

## Commands

```powershell
conda activate xy-plotter
python main.py                                                  # opens the window (S/N auto-generated unless auto_serial_number is false); Run = F8
python backfill.py [--log-dir DIR] [--test-stand NAME] [--dry-run]
python dashboard.py [--log-dir DIR] [--out FILE]
```

- The top-level main.py, backfill.py and dashboard.py are thin wrappers kept so the old commands still work. The code is in `apps/flowgrind/`, and `python -m apps.flowgrind`, `-m apps.flowgrind.backfill` and `-m apps.flowgrind.dashboard` run the same things. Run them from the repo root: the packages are imported from there.

- **The environment is the conda env `xy-plotter`**, defined in [environment.yml](environment.yml): Python 3.14 from conda, and every package from pip, PyQt6 included. A new dependency goes in environment.yml. Then apply it with `conda env update -f environment.yml`.
- `conda` is not on PATH in Claude Code's shell, because it skips the PowerShell profile where `conda init` lives. Call the env's interpreter directly: `& "$env:USERPROFILE\anaconda3\envs\xy-plotter\python.exe" main.py`.
- The env still holds packages from the MCP server the repo dropped (fastmcp, nicegui, mcp and others). The app doesn't use them, so don't treat them as dependencies. The `.venv` in the folder dates from before the switch to conda and isn't kept in step with environment.yml.
- Logs go to `C:\_Data_Log\` by default. During development, point them at a scratch folder first: `$env:FLOW_GRIND_DATALOG_PATH = "<folder>"`.
- The repo has no test suite, linter config or build spec.
- xyplotter/daq.py imports `nidaqmx` unconditionally, so the package must be installed even when the app runs fully simulated.
- `xyplotter.daq.resolve_resource` finds sim files relative to `apps/flowgrind/`, then the exe's folder, `sys._MEIPASS` and the working folder. A PyInstaller build must bundle `apps/flowgrind/sim/`, and must ship `config.yaml` (bundled, or next to the exe so it can be edited on the stand); without it the app won't start.

## Configuration

- **One YAML per application.** Every Flow Grind setting lives in [apps/flowgrind/config.yaml](apps/flowgrind/config.yaml): hardware, DAQ, sweep timing, part identity, display, logging, limits, lap fits and the test sequence. [apps/flowgrind/config.py](apps/flowgrind/config.py) holds no values: it declares each setting's name and kind in `SCHEMA`, loads the YAML at import through the framework's loader ([xyplotter/config.py](xyplotter/config.py)) and sets the module constants the code imports (`from .config import STROKE`). The `daq:` section's schema is the framework's `DAQ_SECTION`. The YAML key is the constant's name in lower case (`limits.leakage_max` → `LEAKAGE_MAX`).
- **Loading is strict.** A missing file, a missing or unknown key or section, or a wrong value stops the app at import with every problem listed. Values are also range-checked: counts and delays > 0, `lap_fit_band` low < high, test IDs unique, `mode` one of `KNOWN_MODES`, and `datalog_ids`/`window_*_ids` only naming tests in `test_sequence`. A new setting needs an entry in `SCHEMA`, an annotation in config.py and a key in config.yaml. A new kind of value goes in `check_value` in xyplotter/config.py.
- **Where it is read from**, first found wins: `FLOW_GRIND_CONFIG` (a path), then config.yaml next to the exe, in `apps/flowgrind/`, or bundled in the exe. Sim file paths in it (`sim/...`) are relative to `apps/flowgrind/`. During development, point `FLOW_GRIND_CONFIG` at a copy so tests don't edit the real file. `FLOW_GRIND_DATALOG_PATH` still overrides `datalog_path`.
- `config.parse_yaml_config(text)` checks YAML text without applying it. The settings dialog uses it before saving. The app reads config.yaml only at startup, so saved changes apply on the next start.
- PyYAML is a dependency, listed in environment.yml.

## Running without hardware

Two switches in config.yaml (`hardware:`) control this:
- `simulation: true`: no DAQ task is created, and idle readouts show zeros.
- `simulate_sweeps: true` (the default): test sweeps replay `apps/flowgrind/sim/*.csv`. When it is on, the live DAQ is used only for idle readouts between tests.

`HardwareInterface.replays_sweeps` is also true when the DAQ task failed to start, so the app keeps working without hardware. The live-sweep path is a stub: `set_valve_mode` only sleeps, and the motion-controller call in `start_sweep` is commented out.

The live sweep's target positions come from `HardwareInterface.sweep_profile(mode)`, which returns `(time, position)`. The lap tests ramp at `lap_rate_far` to ±`lap_null_band`, cross it at `lap_rate_close`, then ramp to −`stroke`; the other tests are a linear `stroke` → −`stroke` sweep of `sweep_steps` steps. The times are nominal, because the live loop doesn't pace itself yet. `sim_replay_profile(file)` gives the same for a replayed sim CSV. The Test Profile window ([apps/flowgrind/profile.py](apps/flowgrind/profile.py)) plots both, so keep it and `start_sweep` on these helpers.

## Architecture

**Framework (`xyplotter/`)** — knows nothing about Flow Grind:
- [plotter.py](xyplotter/plotter.py): `XYPlotter(spec)`, the live window. A `PlotSpec` gives the title, the X axis and the left and right Y axes (`AxisSpec`: name, unit, half range, indicator card label, format, color), which series plot on the left axis, `autoscale`, the right-axis guide levels, quadrant labels and the header marker.
- [program.py](xyplotter/program.py): `TestProgram`, the orchestrator; `Selection` (selector option: name, test IDs, tag colors, `show_steps`); `CycleButton`; the `Hardware` protocol (`connect`, `disconnect`, `is_connected`, `replays_sweeps`, `status_detail`, `read_idle`, `start_sweep`).
- [daq.py](xyplotter/daq.py): `AnalogInput` (NI-DAQmx continuous task, mean of the latest samples) and sim-file helpers.
- [datalog.py](xyplotter/datalog.py): `DataLogger(log_dir, column_names)` (raw log), `ResultsLog(path, rows_for)` and `make_rows` (results.csv), log-name parsing and loading.
- [config.py](xyplotter/config.py): the strict YAML loader and `TestStep`.
- [settings_ui.py](xyplotter/settings_ui.py): `show_settings_menu(fig, anchor_ax, items)`, `open_config_editor(fig, path, check, default_text)` and `open_chart_window(fig, title, picker_label, choices, draw, dock_ax)`.

**Flow Grind (`apps/flowgrind/`)**: [app.py](apps/flowgrind/app.py) → `FlowGrindProgram` ([program.py](apps/flowgrind/program.py), a `TestProgram`), which uses `HardwareInterface` ([hardware.py](apps/flowgrind/hardware.py)), the pure functions in [analysis.py](apps/flowgrind/analysis.py), its results.csv rows ([results.py](apps/flowgrind/results.py)) and the Test Profile chart ([profile.py](apps/flowgrind/profile.py)).

- **The framework knows nothing about tests.** No modes, limits, part numbers or Flow Grind names belong in `xyplotter/`. An application supplies them: a `PlotSpec`, the `Selection`s, a `Hardware`, `rows_for`, and the hooks `analyse(test_id, mode, data_xy) -> str` (required), `prepare_display`, `reset_run_display` and `settings_items`. The program drives the plotter only through its public API: `get_series_xy`, `add_overlay_series(name, ..., owner=test_id)`, `add_annotation`, `set_display_offset`, `zero_series_live`, `arrange_annotations` and the host hooks (`idle_reader`, `is_channels_ready`, `hardware_detail`, `series_labels`, `on_settings`). Keep test-specific drawing in FlowGrindProgram's `_handle_*` methods, and use `self.annotate` and `self.log_result` there.
- **A new application** goes in `apps/<name>/` with its own config.yaml/config.py, hardware, analysis, results rows and a `TestProgram` subclass, and its own entry point. It should not import from another application.
- **The lifecycle follows the original LabVIEW/TestStand convention** (in `TestProgram`): `startup()` connects the hardware, then `preUUT()` sets the S/N. With `auto_serial_number: true` it is generated as `SN{YYYYMMDDHHMMSS}`, which has no `_` so the raw log name still parses; otherwise it is read from stdin. Each Run click calls `execute(test_id)` for every test in the selected group. `postUUT()` runs on window close: it flushes results and writes the raw log. `main()`'s `finally` calls `release()`, so the DAQ task is always closed.
- **Threading is producer/consumer.** `start_sweep` runs on a daemon thread and puts `(series_id, x, y, left, right)` tuples on `plotter.data_queue` (for Flow Grind left = pressure, right = flow; NaN for a channel the sim file lacks). The GUI timer (`_update_plot`) drains the queue and redraws only when the figure is stale. Meanwhile `TestProgram._acquire` spins `plotter.wait()` on the GUI thread until the sweep thread ends and the queue is empty. Never touch matplotlib artists from the sweep thread. `_update_plot` swallows exceptions so the timer can't die, so look for `[Plotter] _update_plot frame failed` in the console.
- **`test_id` is the series ID everywhere.** It is the `TEST_SEQUENCE` key, the plotter's series key and the datalog column source. Series 3 (NoLoad) and 4 (PG) plot on the left (pressure) axis, `plotter.ax` (`_PRESSURE_IDS` in apps/flowgrind/program.py, passed as `PlotSpec.left_series_ids`); all others plot on the right (flow) axis, `plotter.right_ax`.
- **Selector groups** are the `SELECTIONS` in apps/flowgrind/program.py. "All Sequence" runs `WINDOW_2_IDS` (2–5) and does *not* include the 3-way tests. "3-Way Lap" runs `WINDOW_1_IDS` (0, 1). "All Sequence" has `show_steps`, so while it runs the selector shows the name of the first other option that holds the current test. Each Run clears the plot, so `TestProgram` copies curves into `_run_curves` before clearing. That way the raw log holds every test from the session.
- **Axis scaling follows `autoscale`** (config.yaml `display:`, currently false; `PlotSpec.autoscale`). When it is false, the axes stay fixed at each `AxisSpec.half_range`: ±`stroke`, ±`supply_pressure` and ±`flow_limit`, and `_autoscale` does nothing. Curves past those ranges are clipped: the No Load, PG and Leak sim files reach about ±17–19 in against a stroke of 10. When it is true, every axis fits what is drawn (after new samples, overlays and display shifts), and each Run starts again from the config ranges (`_show_default_view`). Any line on `ax` or `right_ax` counts toward the limits, so a static guide must not be a line: the fit-band guides (±`lap_fit_band` × `flow_limit`, `PlotSpec.right_guides`) are minor gridlines for that reason.
- **The widget row above the graph** is pixel-pinned (`_pin` and its helpers), so it holds its layout on resize: the X, left and right indicator cards (Spool Pos., Zero, Pressure and Flow for Flow Grind) on the left; the test selector, Start and the ⚙ settings button on the right. The selector and Start are pinned in `TestProgram._make_plotter`. At a 1000 px window the left row ends at 630 px and the selector starts at 642 px, so widen anything there with care. The gear uses DejaVu Sans because the app font, Tahoma, has no gear glyph.
- **Settings** ([xyplotter/settings_ui.py](xyplotter/settings_ui.py)): the gear calls `on_settings` → `TestProgram._open_settings`, which shows the app's `settings_items()` as a menu. Flow Grind's are Configuration… (the config.yaml text editor, which validates with `parse_yaml_config` before saving) and Test Profile… (a chart window: spool position vs. time per test). It is ignored while a test runs. Both windows are modal and docked to the main window. The editor keeps its offset when the main window moves; a chart window pins its top-right corner to the `dock_ax` top-right corner (the main graph) and follows moves and resizes. Qt is the normal backend; the Tk fallback mirrors both windows but has not been run.
- **Display shifts never change data.** `LAP_DISPLAY_SHIFT` and `LEAK_DISPLAY_ZERO` move only the drawn artists, via `set_display_offset` and `zero_series_live`. `series_data`, the analysis results and both logs use the raw measured values. Keep that separation.
- **Adding a Flow Grind test takes more than a config.yaml entry.** A new `tests.test_sequence` entry also needs (all in `apps/flowgrind/`):
  - its mode added to `KNOWN_MODES` in config.py
  - a sim CSV in sim/
  - an analysis function in analysis.py
  - a `_handle_*` method and its dispatch in `FlowGrindProgram.analyse`
  - a `Selection` in `SELECTIONS` (program.py), if it gets its own selector option
  - `result_rows` and `RESULT_TESTS` in results.py
  - `recompute` in backfill.py
  - `CURVE_MODES` in dashboard.py
  - `_PRESSURE_IDS` in program.py, if it plots pressure

## Logs and their compatibility constraints

- **One run is one S/N session.** Its `run_id` is the raw log's file name, `{P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv`, fixed when the first result is logged. Rows are appended to `results.csv` as each test finishes. The raw log is written once, in `postUUT`.
- **Raw log columns** are `{mode}_X` and `{mode}_Y`, ordered by `DATALOG_IDS` (config.yaml `logging.datalog_ids`; `DataLogger`'s `column_names` keeps that order). The 3-way tests come last so older logs keep their column positions. Don't reorder them.
- **`results.csv` is long format**, with one row per measured value. `append_result_rows` refuses a file whose header differs from `RESULT_COLUMNS`, so a new test must add rows, not columns. The dashboard groups by the `RESULT_TESTS` names, so keep them stable.
- If `results.csv` is locked (for example, open in Excel), `ResultsLog` keeps the rows pending and retries.
- **The PG limit is logged as `PRESSURE_GAIN_MIN / 1000`** in psi/thou. The app compares against `PRESSURE_GAIN_MIN` before converting units; see the comment in `result_rows` (apps/flowgrind/results.py).
- **backfill.py** recomputes results for older raw logs using the same analysis.py functions, and writes `source="recomputed"`. It marks `simulated=True` when a curve matches a sim file or duplicates another log.
- **dashboard.py** fills the `__DASHBOARD_DATA__` JSON slot in [dashboard_template.html](apps/flowgrind/dashboard_template.html). The output must stay a single offline file that loads nothing from the network.

## Domain reference

- **Lap tangents:** each tangent is a linear fit to the points `LAP_FIT_BAND` (fractions of `FLOW_LIMIT`) above and below the reference flow. The reference is 0 gpm for the 4-way lap and the flat step for the 3-way lap.
- **3-way lap uses the chart method.** Each port (C1 = AB sweep, C2 = CD sweep) is read like the flow-grind charts. A reference line runs through the curve's flat lapped step, which is the median flow of the samples with |x| ≤ `LAP_STEP_WINDOW`; with fewer than `LAP_STEP_MIN_POINTS` samples the step isn't found and no lap is measured. There is a tangent on the sloped side above and below it. Lap = the distance between the tangents along the step line, positive-side edge − negative-side edge: > 0 is overlap, < 0 is underlap.
- **`LAP_DISPLAY_SHIFT`:** after the lap is computed on the raw profile, each 3-way sweep is drawn shifted, with its step line, tangents, edge markers and lap label, so that the red (down) edge on the step line lands on (0, 0): dx = −(red edge x), dy = −(step flow). Results don't change.
- **`LEAK_DISPLAY_ZERO`:** the leakage sweep is drawn shifted so its lowest point within the stroke sits on 0 gpm; the peak then reads the leakage (peak − lowest) on the flow axis. Results and logs use the measured flow.
- [documents/SOURCES.md](documents/SOURCES.md) indexes the reference material. US5333112 defines the lap method. `documents/TPI_FG.py` and `documents/XYPlotter.py` are the original program the app was refactored from; they are for reference only and the app doesn't import them.
