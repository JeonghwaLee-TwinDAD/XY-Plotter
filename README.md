Flow Grind
==========

Overview
--------
Test-stand application for flow-grinding spool valves. It sweeps the spool
with an NI-DAQmx device (PXIe-4300), plots flow and pressure against spool
position live, runs the flow-grind tests (3-way and 4-way lap, no-load drift,
pressure gain, leakage), annotates the results on the plot, and logs each run
to CSV.

Key files
---------
- main.py — entry point: asks for the serial number, starts the test program,
  releases the hardware on exit.
- tpi.py — TPI, the test program interface: test sequence, cycle menu, analysis
  calls, annotations and the results box.
- plotter.py — FlowGrindPlotter, the live plot window: indicator cards, Run/Zero
  buttons, hardware status lamp, display shifts and automatic label placement.
- analysis.py — analysis for each test (lap chart method, no-load drift,
  pressure gain, leakage).
- hardware.py — HardwareInterface: NI-DAQmx acquisition and simulated sweeps.
- datalogger.py — DataLogger: writes each run's raw curves to a timestamped CSV;
  ResultsLog: appends each test's values, limits and PASS/FAIL to results.csv.
- backfill.py — adds results.csv rows for raw logs written before results were
  logged, recomputed with the same analysis.
- dashboard.py — builds dashboard.html (from dashboard_template.html): yield,
  fails by test, trends and distributions against the limits, and each run's
  curves. One offline file with the data embedded.
- config.py — test sequence, limits, DAQ channels and simulation switches.
- FG Sim Files/ — recorded sweeps replayed when SIMULATE_SWEEPS is on.
- documents/ — reference patents, articles, validation reports and the original
  program the app was refactored from.

Requirements
------------
- Python 3.10+ (environment.yml uses 3.14)
- numpy, matplotlib, PyQt6 (Qt window; without PyQt6 matplotlib falls back to Tk)
- scipy (analysis) and pandas (logging)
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
.venv\Scripts\python -m pip install numpy matplotlib PyQt6 scipy pandas nidaqmx

Run
---
With the environment active:

python main.py

Enter the serial number, choose a test in the selector, then press Run (F8).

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
