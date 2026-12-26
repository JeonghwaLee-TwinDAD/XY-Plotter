# CLAUDE.md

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
- xyplotter/daq.py imports `nidaqmx` unconditionally, so the package must be installed even when the app runs fully simulated.
- `xyplotter.daq.resolve_resource` finds sim files relative to `apps/flowgrind/`, then the exe's folder, `sys._MEIPASS` and the working folder. A PyInstaller build must bundle `apps/flowgrind/sim/`, and must ship `config.yaml` (bundled, or next to the exe so it can be edited on the stand); without it the app won't start.

## Configuration

- **One YAML per application.** Every Flow Grind setting lives in [apps/flowgrind/config.yaml](apps/flowgrind/config.yaml): hardware, DAQ, sweep timing, part identity, display, logging, limits, lap fits and the test sequence. [apps/flowgrind/config.py](apps/flowgrind/config.py) holds no values: it has one frozen dataclass per YAML section (`Hardware`, `Limits`, …) with the same key names and each key's type, and `Config`, which holds the sections. It loads the YAML at import through the framework's loader ([xyplotter/config.py](xyplotter/config.py)) into one object, `config`. The code uses the YAML's own names: `from .config import config`, then `config.limits.leakage_max`. The `daq:` section's class is the framework's `Daq`.
- **Loading is strict.** A missing file, a missing or unknown key or section, or a wrong value stops the app at import with every problem listed. Values are also range-checked: counts and delays > 0, `lap_fit_band` low < high, test IDs unique, `mode` one of `KNOWN_MODES`, and `datalog_ids`/`window_*_ids` only naming tests in `test_sequence`. A new setting needs a key in config.yaml and one line in its section's class in config.py. The field's type sets the check (`bool`, `int`, `float`, `str`, or `PosInt`, `PosFloat`, `Band`, `XYScale`, `TestIds`, `TestSequence` from xyplotter/config.py). A new kind of value needs a type there and a case in `check_value`.
- **Where it is read from**, first found wins: `FLOW_GRIND_CONFIG` (a path), then config.yaml next to the exe, in `apps/flowgrind/`, or bundled in the exe. Sim file paths in it (`sim/...`) are relative to `apps/flowgrind/`. During development, point `FLOW_GRIND_CONFIG` at a copy so tests don't edit the real file. `FLOW_GRIND_DATALOG_PATH` still overrides `datalog_path`.
- `parse_yaml_config(text)` in config.py checks YAML text without applying it. The Configuration page uses it before saving. The app reads config.yaml only at startup, so saved changes apply on the next start.

## Running without hardware

Two switches in config.yaml (`hardware:`) control this:
- `simulation: true`: no DAQ task is created, and idle readouts show zeros.
- `simulate_sweeps: true` (the default): test sweeps replay `apps/flowgrind/sim/*.csv`. When it is on, the live DAQ is used only for idle readouts between tests.

`HardwareInterface.replays_sweeps` is also true when the DAQ task failed to start, so the app keeps working without hardware. The live-sweep path is a stub: `set_valve_mode` only sleeps, and the motion-controller call in `start_sweep` is commented out.

## Architecture

Folder-specific notes load on demand: [xyplotter/CLAUDE.md](xyplotter/CLAUDE.md) (window, widget row, dock pane, axis scaling) and [apps/flowgrind/CLAUDE.md](apps/flowgrind/CLAUDE.md) (sweep timing, Test Profile page, adding a test, domain reference).

- **The framework knows nothing about tests.** No modes, limits, part numbers or Flow Grind names belong in `xyplotter/`. An application supplies them: a `PlotSpec`, the `Selection`s, a `Hardware`, `rows_for`, and the hooks `analyse(test_id, mode, data_xy) -> str` (required), `prepare_display`, `track_sweep`, `reset_run_display`, `selection_changed` and `pane_pages`. `XYPlotter` and its child classes drive the window only through its public API: `get_series_xy`, `add_overlay_series(name, ..., owner=test_id)`, `add_annotation`, `set_display_offset`, `zero_series_live`, `arrange_annotations` and the host hooks (`idle_reader`, `is_channels_ready`, `hardware_detail`, `series_labels`, `on_toggle_pane`, `set_pane_open`). Keep test-specific drawing in FlowGrind's `_handle_*` methods, and use `self.annotate` and `self.log_result` there.
- **A new application** goes in `apps/<name>/` with its own config.yaml/config.py, hardware, analysis, results rows and an `XYPlotter` child class, and its own entry point. It should not import from another application.
- **The lifecycle follows the original LabVIEW/TestStand convention** (in `XYPlotter`): `startup()` connects the hardware, then `preUUT()` sets the S/N. With `auto_serial_number: true` it is generated as `SN{YYYYMMDDHHMMSS}`, which has no `_` so the raw log name still parses; otherwise it is read from stdin. Each Run click calls `execute(test_id)` for every test in the selected group. `postUUT()` runs on window close: it flushes results and writes the raw log. `main()`'s `finally` calls `release()`, so the DAQ task is always closed.
- **Threading is producer/consumer.** `start_sweep` runs on a daemon thread and puts `(series_id, x, y, left, right)` tuples on `window.data_queue` (for Flow Grind left = pressure, right = flow; NaN for a channel the sim file lacks). The GUI timer (`_update_plot`) drains the queue and redraws only when the figure is stale. Meanwhile `XYPlotter._acquire` spins `window.wait()` on the GUI thread until the sweep thread ends and the queue is empty. Never touch matplotlib artists from the sweep thread. `_update_plot` swallows exceptions so the timer can't die, so look for `[Plotter] _update_plot frame failed` in the console.
- **`test_id` is the series ID everywhere.** It is the `tests.test_sequence` key, the window's series key and the datalog column source. Series 3 (NoLoad) and 4 (PG) plot on the left (pressure) axis, `window.ax` (`_PRESSURE_IDS` in apps/flowgrind/flowgrind.py, passed as `PlotSpec.left_series_ids`); all others plot on the right (flow) axis, `window.right_ax`.
- **Selector groups** are the `SELECTIONS` in apps/flowgrind/flowgrind.py. "All Sequence" runs `tests.window_2_ids` (2–5) and does *not* include the 3-way tests. "3-Way Lap" runs `tests.window_1_ids` (0, 1). "All Sequence" has `show_steps`, so while it runs the selector shows the name of the first other option that holds the current test. Each Run clears the plot, so `XYPlotter` copies curves into `_run_curves` before clearing. That way the raw log holds every test from the session.
- **Display shifts never change data.** `display.lap_display_shift` and `display.leak_display_zero` move only the drawn artists, via `set_display_offset` and `zero_series_live`. `series_data`, the analysis results and both logs use the raw measured values. Keep that separation.

## Logs and their compatibility constraints

- **One run is one S/N session.** Its `run_id` is the raw log's file name, `{P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv`, fixed when the first result is logged. Rows are appended to `results.csv` as each test finishes. The raw log is written once, in `postUUT`.
- **Raw log columns** are `{mode}_X` and `{mode}_Y`, ordered by `logging.datalog_ids` (config.yaml `logging.datalog_ids`; `DataLogger`'s `column_names` keeps that order). The 3-way tests come last so older logs keep their column positions. Don't reorder them.
- **`results.csv` is long format**, with one row per measured value. `append_result_rows` refuses a file whose header differs from `RESULT_COLUMNS`, so a new test must add rows, not columns. The dashboard groups by the `RESULT_TESTS` names, so keep them stable.
- If `results.csv` is locked (for example, open in Excel), `ResultsLog` keeps the rows pending and retries.
- **The PG limit is logged as `limits.pressure_gain_min / 1000`** in psi/thou. The app compares against `limits.pressure_gain_min` before converting units; see the comment in `result_rows` (apps/flowgrind/results.py).
- **backfill.py** recomputes results for older raw logs using the same analysis.py functions, and writes `source="recomputed"`. It marks `simulated=True` when a curve matches a sim file or duplicates another log.
- **dashboard.py** fills the `__DASHBOARD_DATA__` JSON slot in [dashboard_template.html](apps/flowgrind/dashboard_template.html). The output must stay a single offline file that loads nothing from the network.


## Agent skills

### Issue tracker

Issues and specs live as GitHub issues in `JeonghwaLee-TwinDAD/XY-Plotter`, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
