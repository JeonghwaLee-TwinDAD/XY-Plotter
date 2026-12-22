# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Flow Grind is a Windows test-stand app for flow-grinding spool valves. It sweeps the spool, reads an NI-DAQmx PXIe-4300, plots flow or pressure against spool position live in a matplotlib window, runs the analysis for each test, annotates the plot and logs to CSV. The tests are 3-way lap (C1 and C2), 4-way lap, no-load drift, pressure gain and leakage. The README covers install and usage.

## Commands

```powershell
conda activate xy-plotter
python main.py                                                  # prompts for S/N on the console, then opens the window; Run = F8
python backfill.py [--log-dir DIR] [--test-stand NAME] [--dry-run]
python dashboard.py [--log-dir DIR] [--out FILE]
```

- **The environment is the conda env `xy-plotter`**, defined in [environment.yml](environment.yml): Python 3.14 from conda, and every package from pip, PyQt6 included. A new dependency goes in environment.yml. Then apply it with `conda env update -f environment.yml`.
- `conda` is not on PATH in Claude Code's shell, because it skips the PowerShell profile where `conda init` lives. Call the env's interpreter directly: `& "$env:USERPROFILE\anaconda3\envs\xy-plotter\python.exe" main.py`.
- The env still holds packages from the MCP server the repo dropped (fastmcp, nicegui, mcp and others). The app doesn't use them, so don't treat them as dependencies. The `.venv` in the folder dates from before the switch to conda and isn't kept in step with environment.yml.
- Logs go to `C:\_Data_Log\` by default. During development, point them at a scratch folder first: `$env:FLOW_GRIND_DATALOG_PATH = "<folder>"`.
- The repo has no test suite, linter config or build spec.
- hardware.py imports `nidaqmx` unconditionally, so the package must be installed even when the app runs fully simulated.
- `hardware._resolve_sim_path` searches `sys._MEIPASS` and the exe's folder. A PyInstaller build must bundle `FG Sim Files/`.

## Running without hardware

Two switches in [config.py](config.py) control this:
- `SIMULATION = True`: no DAQ task is created, and idle readouts show zeros.
- `SIMULATE_SWEEPS = True` (the default): test sweeps replay `FG Sim Files/*.csv`. When it is on, the live DAQ is used only for idle readouts between tests.

`HardwareInterface.replays_sweeps` is also true when the DAQ task failed to start, so the app keeps working without hardware. The live-sweep path is a stub: `set_valve_mode` only sleeps, and the motion-controller call in `sweep_spool` is commented out.

## Architecture

The layers are `main.py` → `TPI` ([tpi.py](tpi.py)), which orchestrates `FlowGrindPlotter` ([plotter.py](plotter.py)), `HardwareInterface` ([hardware.py](hardware.py)), the pure functions in [analysis.py](analysis.py), and `DataLogger`/`ResultsLog` ([datalogger.py](datalogger.py)).

- **The plotter knows nothing about tests.** No modes, limits or part numbers belong in plotter.py. TPI drives it only through its public API: `get_series_xy`, `add_overlay_series(name, ..., owner=test_id)`, `add_annotation`, `set_display_offset`, `zero_series_live`, `arrange_annotations` and the host hooks (`idle_reader`, `is_channels_ready`, `hardware_detail`, `series_labels`). Keep test-specific drawing in TPI's `_handle_*` methods.
- **The lifecycle follows the original LabVIEW/TestStand convention:** `startup()` connects the DAQ, then `preUUT()` reads the S/N from stdin. Each Run click calls `execute(test_id)` for every test in the selected group. `postUUT()` runs on window close: it flushes results and writes the raw log. `main()`'s `finally` calls `release()`, so the DAQ task is always closed.
- **Threading is producer/consumer.** `sweep_spool` runs on a daemon thread and puts `(series_id, x, y, flow, pressure)` tuples on `plotter.data_queue`. The GUI timer (`_update_plot`) drains the queue and redraws only when the figure is stale. Meanwhile `TPI._acquire` spins `plotter.wait()` on the GUI thread until the sweep thread ends and the queue is empty. Never touch matplotlib artists from the sweep thread. `_update_plot` swallows exceptions so the timer can't die, so look for `[Plotter] _update_plot frame failed` in the console.
- **`test_id` is the series ID everywhere.** It is the `TEST_SEQUENCE` key, the plotter's series key and the datalog column source. Series 3 (NoLoad) and 4 (PG) plot on the pressure axis (`_DEFAULT_PRESSURE_IDS` in plotter.py); all others plot on `flow_ax`.
- **Selector groups** are mapped in `TPI._on_restart`. "All Sequence" runs `WINDOW_2_IDS` (2–5) and does *not* include the 3-way tests. "3-Way Lap" runs `WINDOW_1_IDS` (0, 1). Each Run clears the plot, so TPI copies curves into `_run_curves` before clearing. That way the raw log holds every test from the session.
- **Every plot axis autoscales** to what is drawn (`FlowGrindPlotter._autoscale`, after new samples, overlays and display shifts). Each Run starts again from the config ranges (`_show_default_view`). Any line on `ax` or `flow_ax` counts toward the limits, so a static guide must not be a line: the ±10 %/±30 % fit-band guides are minor gridlines for that reason.
- **Display shifts never change data.** `LAP_DISPLAY_SHIFT` and `LEAK_DISPLAY_ZERO` move only the drawn artists, via `set_display_offset` and `zero_series_live`. `series_data`, the analysis results and both logs use the raw measured values. Keep that separation.
- **Adding a test takes more than the config.py comment suggests.** A new `TEST_SEQUENCE` entry also needs:
  - a sim CSV
  - an analysis function
  - a `_handle_*` method and its dispatch in `_analyse_and_annotate`
  - the selector option, `_TAG_STYLE`, `_SELECTOR_NAME` and its group in `_on_restart`
  - `result_rows` and `RESULT_TESTS` in datalogger.py
  - `recompute` in backfill.py
  - `CURVE_MODES` in dashboard.py
  - `_DEFAULT_PRESSURE_IDS`, if it plots pressure

## Logs and their compatibility constraints

- **One run is one S/N session.** Its `run_id` is the raw log's file name, `{P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv`, fixed when the first result is logged. Rows are appended to `results.csv` as each test finishes. The raw log is written once, in `postUUT`.
- **Raw log columns** are `{mode}_X` and `{mode}_Y`, ordered by `DATALOG_IDS`. The 3-way tests come last so older logs keep their column positions. Don't reorder them.
- **`results.csv` is long format**, with one row per measured value. `append_result_rows` refuses a file whose header differs from `RESULT_COLUMNS`, so a new test must add rows, not columns. The dashboard groups by the `RESULT_TESTS` names, so keep them stable.
- If `results.csv` is locked (for example, open in Excel), `ResultsLog` keeps the rows pending and retries.
- **The PG limit is logged as `PRESSURE_GAIN_MIN / 1000`** in psi/thou. The app compares against `PRESSURE_GAIN_MIN` before converting units; see the comment in `result_rows`.
- **backfill.py** recomputes results for older raw logs using the same analysis.py functions, and writes `source="recomputed"`. It marks `simulated=True` when a curve matches a sim file or duplicates another log.
- **dashboard.py** fills the `__DASHBOARD_DATA__` JSON slot in [dashboard_template.html](dashboard_template.html). The output must stay a single offline file that loads nothing from the network.

## Domain reference

- 3-way lap uses the chart method. A reference line runs through the flat step, which is the median flow within `LAP_STEP_WINDOW` of x = 0. Tangents are fit inside `LAP_FIT_BAND`. Lap = positive-side edge − negative-side edge: > 0 is overlap, < 0 is underlap. config.py documents the details.
- [documents/SOURCES.md](documents/SOURCES.md) indexes the reference material. US5333112 defines the lap method. `documents/TPI_FG.py` and `documents/XYPlotter.py` are the original program the app was refactored from; they are for reference only and the app doesn't import them.
