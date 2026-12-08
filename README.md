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
- datalogger.py — DataLogger: writes each run to a timestamped CSV.
- config.py — test sequence, limits, DAQ channels and simulation switches.
- FG Sim Files/ — recorded sweeps replayed when SIMULATE_SWEEPS is on.
- documents/ — reference patents, articles, validation reports and the original
  program the app was refactored from.

Requirements
------------
- Python 3.10+
- numpy, matplotlib, PyQt6 (Qt window; without PyQt6 matplotlib falls back to Tk)
- nidaqmx 1.5+ and NI-DAQmx drivers for live acquisition

Install
-------
python -m venv .venv
.venv\Scripts\python -m pip install numpy matplotlib PyQt6 nidaqmx

Run
---
.venv\Scripts\python main.py

Enter the serial number, choose a test in the selector, then press Run (F8).
