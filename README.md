XY Plotter
==========

Overview
--------
A framework for XY-plotter test stands (xyplotter/), and the applications
built on it (apps/). Flow Grind is the first application.

Flow Grind is the test-stand application for flow-grinding spool valves. It sweeps the spool
with an NI-DAQmx device (PXIe-4300), plots flow and pressure against spool
position live, runs the flow-grind tests (3-way and 4-way lap, no-load drift,
pressure gain, leakage), annotates the results on the plot, and logs each run
to CSV.

Layout
------
xyplotter/ — the framework; it knows nothing about a particular test:
- plotter.py — XYPlotter, the parent class of every application: selector
  groups, the startup → preUUT → execute → postUUT lifecycle, acquisition,
  results box and logging. Also the Hardware protocol.
- window.py — PlotWindow, the live plot window an XYPlotter owns: X against two
  Y axes, indicator cards, Start/Zero/dock pane buttons, hardware status lamp,
  display shifts and automatic label placement. PlotSpec/AxisSpec say what the
  axes are.
- daq.py — AnalogInput (NI-DAQmx continuous task) and sim-file helpers.
- datalog.py — DataLogger: writes each run's raw curves to a timestamped CSV;
  ResultsLog: appends each test's values, limits and PASS/FAIL to results.csv.
- config.py — strict YAML config loader, checked against an app's config classes.
- dock_pane.py — the foldable pane at the main window's right, one tab per page.
- chart_page.py, config_page.py — its pages: a chart, and a config.yaml editor.

apps/flowgrind/ — the Flow Grind application:
- app.py — entry point: sets the serial number, starts FlowGrind,
  releases the hardware on exit.
- flowgrind.py — FlowGrind, a child class of XYPlotter: the plot's axes, selector groups, and each
  test's analysis calls and annotations.
- analysis.py — analysis for each test (lap chart method, no-load drift,
  pressure gain, leakage).
- hardware.py — HardwareInterface: the stand's DAQ channels, sweep profiles and
  simulated sweeps.
- results.py — what each test writes to results.csv.
- profile.py — the Test Profile chart (spool position vs. time).
- config.yaml / config.py — every setting, and the classes (one per YAML
  section, same names) it is checked against.
- backfill.py — adds results.csv rows for raw logs written before results were
  logged, recomputed with the same analysis.
- dashboard.py — builds dashboard.html (from dashboard_template.html): yield,
  fails by test, trends and distributions against the limits, and each run's
  curves. One offline file with the data embedded.
- sim/ — recorded sweeps replayed when simulate_sweeps is on.

main.py, backfill.py and dashboard.py at the top level start the Flow Grind
versions, so the old commands still work.

documents/ — reference patents, articles, validation reports and the original
program the app was refactored from.

Requirements
------------
- Python 3.10+ (environment.yml uses 3.14)
- numpy, matplotlib, PyQt6 (Qt window; without PyQt6 matplotlib falls back to Tk)
- scipy (analysis), pandas (logging) and PyYAML (configuration)
- nidaqmx 1.5+ (needed even when fully simulated) and the NI-DAQmx driver for
  live acquisition

Install
-------
With Anaconda or Miniconda, in this folder:

conda env create -f environment.yml
conda activate xy-plotter

After environment.yml changes, update the environment with
conda env update -f environment.yml

Without conda:

python -m venv .venv
.venv\Scripts\python -m pip install numpy matplotlib PyQt6 scipy pandas pyyaml nidaqmx

Run
---
With the environment active:

python main.py                  (or: python -m apps.flowgrind)

The serial number is generated (set auto_serial_number: false in
apps/flowgrind/config.yaml to type it in). Choose a test in the dropdown, then
press Start (F8). The arrow button (<< / >>) unfolds and folds the pane at the right: Test
Profile (the test chosen in the dropdown, or the one running) and Configuration
(edit config.yaml; changes apply on the next start).

Results and dashboard
---------------------
Each run (serial-number entry to window close) writes its raw curves to
C:\_Data_Log\{P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv, and each finished test appends
rows to C:\_Data_Log\results.csv under that file name (run_id): one row per
measured value, with its limits, PASS/FAIL and whether the sweep was simulated.
Set FLOW_GRIND_DATALOG_PATH to use another folder (e.g. while developing).

python backfill.py [--log-dir DIR] [--dry-run]
python dashboard.py [--log-dir DIR] [--out FILE]

dashboard.html is written to the log folder unless --out is given.
