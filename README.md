# XY Plotter

A framework for XY-plotter test stands (`xyplotter/`) and the applications built on it (`apps/`). The first application is **Flow Grind**, the test-stand app for flow-grinding spool valves.

Flow Grind sweeps the spool with an NI-DAQmx device (PXIe-4300) and plots flow and pressure against spool position live. It runs the flow-grind tests, shows the results on the plot and logs each run to CSV. The tests are 3-way lap (C1 and C2), 4-way lap, no-load drift, pressure gain and leakage.

## For the test stand

### Install

1. Install Python 3.14 or later from python.org, and tick "Add python.exe to PATH".
2. For live measurements, install the NI-DAQmx driver from NI.
3. In this folder, install the packages:

   ```
   python -m pip install numpy matplotlib PyQt6 scipy pandas pyyaml nidaqmx
   ```

4. Check that the app will get its normal Qt window:

   ```
   python -c "import matplotlib.pyplot, matplotlib; print(matplotlib.get_backend())"
   ```

   It should print `qtagg`. If it prints `tkagg`, PyQt6 is missing. The app still starts, but in a plainer fallback window: the toolbar is at the bottom and the pane's divider can't be dragged.

With Anaconda or Miniconda you can use the environment file instead: `conda env create -f environment.yml`, then `conda activate xy-plotter`.

### Run a test

```
python main.py
```

1. The window opens with a generated serial number (`SN` plus the date and time). To type it in instead, set `auto_serial_number: false` in `apps/flowgrind/config.yaml`.
2. Pick a test group in the dropdown: 3-Way Lap, All Sequence (4-way lap, no-load drift, pressure gain and leakage), or one test on its own.
3. Press **Start**, or F8. Each test sweeps the spool, draws its curve and adds its result to the box on the plot.
4. Close the window when the part is done. Closing it saves the run's raw curves.

The toolbar shows the DAQ status: green means ready, blue means a test is measuring, orange means offline (the app then replays recorded sweeps), and grey means standby. Hover over the status to see the details.

### The side pane

The **<<** button at the top right opens a pane beside the graph; **>>** closes it. It has two tabs:

- **Test Profile** shows how the spool moves over time for the test chosen in the dropdown. While a test runs, a red line shows how far it has got.
- **Configuration** is an editor for `apps/flowgrind/config.yaml`. **Save** checks the file first and refuses anything invalid. Changes apply the next time the app starts.

Opening the pane widens the window so the graph keeps its size, and closing it gives that width back. The window can't be made smaller than its starting size.

### Results and the dashboard

Logs go to `C:\_Data_Log\`:

- `{P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv` holds the raw curves of one run (one serial number), written when the window closes.
- `results.csv` gets one row per measured value as each test finishes: value, limits, PASS/FAIL, and whether the sweep was simulated. If it's open in Excel, the rows wait and are written once it's closed.

To send logs elsewhere, set the environment variable `FLOW_GRIND_DATALOG_PATH` to a folder.

```
python dashboard.py [--log-dir DIR] [--out FILE]
python backfill.py [--log-dir DIR] [--test-stand NAME] [--dry-run]
```

- **dashboard.py** builds `dashboard.html` in the log folder (or at `--out`): yield, fails by test, trends and distributions against the limits, and each run's curves. It's a single file that works offline.
- **backfill.py** adds results.csv rows for raw logs written before results were logged, recomputed with the same analysis. `--dry-run` lists what it would add.

## For developers

### Layout

- `xyplotter/` is the framework. It knows nothing about any particular test:
  - the live plot window
  - `XYPlotter`, the parent class every application builds on
  - the DAQ reader
  - the logs
  - the strict YAML config loader
  - the side pane and its chart and config pages
- `apps/flowgrind/` is the Flow Grind application:
  - its `config.yaml` (every setting) and `config.py`
  - the hardware interface
  - the test analysis
  - the results.csv rows
  - the Test Profile chart
  - backfill and the dashboard
  - `sim/`, the recorded sweeps
- `main.py`, `backfill.py` and `dashboard.py` at the top level start the Flow Grind versions. `python -m apps.flowgrind` works too. Run them from this folder.
- `documents/` holds reference patents, articles, validation reports and the original program the app was refactored from.

### Running without hardware

Two settings under `hardware:` in `config.yaml`:

- `simulate_sweeps: true` (the default) replays the recorded sweeps in `sim/` for every test. The DAQ is then used only for the live readings between tests.
- `simulation: true` doesn't open the DAQ at all.

Replayed sweeps run on the same clock as a live sweep, sped up by `sim_replay_speed` under `sweep:` (10 by default, so a replayed lap test takes about 1 s instead of the 10 s a live one takes; 1 = real time).

If the DAQ can't be opened, the app replays the sim files anyway. The `nidaqmx` package must be installed even when fully simulated.

### More

[CLAUDE.md](CLAUDE.md) covers the details. It explains the configuration rules, the lifecycle and threading, how the side pane lines up with the graph, what adding a test takes, and which log formats must stay compatible.
