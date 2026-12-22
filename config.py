"""
config.py
---------
Central configuration for the Flow Grind test system.
All hardware limits, pass/fail thresholds, and test definitions live here.
Edit this file to adapt the system to a new part number or test stand.
"""

import os
from dataclasses import dataclass
from typing import Dict, Tuple


# ---------------------------------------------------------------------------
# Hardware / fixture constants
# ---------------------------------------------------------------------------
SIMULATION: bool = False            # True → no DAQ task at all (idle indicators read zeros); False → connect a live NI-DAQmx task (incl. virtual/simulated devices configured in NI MAX), used for idle indicator reads
SIMULATE_SWEEPS: bool = True        # True → test sweeps replay the CSV files in FG Sim Files/, regardless of SIMULATION (live DAQ is still used for idle indicator reads between tests)

SUPPLY_PRESSURE: float  = 3000.0       # psi
STROKE: float           = 10.0         # thousandths of an inch (sweep half-range; x half-range of the empty plot — the axes autoscale to the data)
FLOW_LIMIT: float       = 10.0         # gpm (lap fit-band scale; flow half-range of the empty plot)
SCALE_FACTOR: Dict[str, float] = {
    "X": 0.0025,   # encoder counts → inches
    "Y": 1.0,      # Hz → gpm
}

# Raw logs and results.csv go here.  Set FLOW_GRIND_DATALOG_PATH to write
# somewhere else (e.g. a temp folder while developing).
DATALOG_PATH: str = os.environ.get("FLOW_GRIND_DATALOG_PATH", "C:\\_Data_Log\\")
RESULTS_FILE_NAME: str = "results.csv"   # one row per measured value, in DATALOG_PATH


# ---------------------------------------------------------------------------
# Part / stand identity
# ---------------------------------------------------------------------------
PART_NUMBER:        str = "28010712-105"
TEST_STAND_NUMBER:  str = "FGV2-001"


# ---------------------------------------------------------------------------
# Pass / fail thresholds
# ---------------------------------------------------------------------------
LAP_CONDITION:          float = 0.00034   # inches of overlap (3-way C1 and C2)
OVERLAP_CONDITION:      float = 0.3       # 3-way C1 overlap upper bound

LAB_DISPLACEMENT_MAX:   float = 0.0006   # dS upper bound  (warning only)
LAB_DISPLACEMENT_MIN:   float = 0.0003   # dS lower bound  (warning only)

NO_LOAD_DRIFT_MAX:      float = 850.0    # psi
NO_LOAD_DRIFT_MIN:      float = 150.0    # psi

LEAKAGE_MAX:            float = 0.04     # gpm
# Draw the leakage sweep shifted so its lowest point within the stroke sits on
# 0 gpm; the peak then reads the leakage (peak − lowest) on the flow axis.
# Display only — the result and the logged data use the measured flow.
LEAK_DISPLAY_ZERO:      bool  = True

PRESSURE_GAIN_MIN:      float = 300.0    # psi/inch
PRESSURE_GAIN_X_SCALE:  float = 0.05     # encoder counts → thou (PG test only)

NEUTRAL_PRESSURE_MAX:   float = 2500.0   # psi
NEUTRAL_PRESSURE_MIN:   float = 1000.0   # psi

SUPPLY_PRESSURE_TOLERANCE: float = 25.0  # psi


# ---------------------------------------------------------------------------
# Lap fits (3-way and 4-way)
# Each lap tangent is a linear fit to the points LAP_FIT_BAND (fractions of
# FLOW_LIMIT) above / below the reference flow: 0 gpm for the 4-way lap, the
# flat step for the 3-way lap.
#
# 3-way lap (chart method): each port (C1 = AB sweep, C2 = CD sweep) is read
# like the flow-grind charts — a reference line through the curve's flat
# lapped step, a tangent on the sloped side above and below it, and the lap =
# distance between the tangents along the step line (positive-side edge
# minus negative-side edge: > 0 overlap, < 0 underlap).  The step flow is the
# median flow of samples with |x| <= LAP_STEP_WINDOW.
#
# LAP_DISPLAY_SHIFT: after the lap is computed on the raw profile, each 3-way
# sweep is drawn moved in X and Y — with its step line, tangents, edge
# markers and lap label — so the red (down) edge on the step line lands on
# (0, 0):   dx = -(red edge x),   dy = -(step flow).   Results don't change.
# ---------------------------------------------------------------------------
LAP_FIT_BAND: Tuple[float, float] = (0.1, 0.3)
LAP_STEP_WINDOW:     float = 1.0   # half-width around x = 0 used to find the flat step, x-axis units
LAP_STEP_MIN_POINTS: int   = 3     # fewer samples in the window → step not found, lap not measured
LAP_DISPLAY_SHIFT:   bool  = True


# ---------------------------------------------------------------------------
# Test sequence definition
# Each entry maps a logical test_id to its mode string, window title, CSV
# simulation file, and short label (shown on the indicator cards next to a
# reading that test produced).  Adding a new test point means adding one
# entry here.
# ---------------------------------------------------------------------------
@dataclass
class TestConfig:
    test_id:  int
    mode:     str
    title:    str
    sim_file: str
    label:    str


TEST_SEQUENCE: Dict[int, TestConfig] = {
    0: TestConfig(0, "3way-C1",  "Flow Grind - 3way Lap",      "FG Sim Files/3way_AB.csv", "3-Way C1"),
    1: TestConfig(1, "3way-C2",  "Flow Grind - 3way Lap",      "FG Sim Files/3way_CD.csv", "3-Way C2"),
    2: TestConfig(2, "4wayLap",  "Flow Grind - 4way Lap",      "FG Sim Files/4way_AB.csv", "4-Way"),
    3: TestConfig(3, "NoLoad",   "Flow Grind - No Load Drift", "FG Sim Files/NoLoad.csv",  "No Load"),
    4: TestConfig(4, "PG",       "Flow Grind - Pressure Gain", "FG Sim Files/PG.csv",      "PG"),
    5: TestConfig(5, "Leak",     "Flow Grind - Leakage",       "FG Sim Files/Leak.csv",    "Leak"),
}

# Which test_ids belong to window 1 vs window 2
WINDOW_1_IDS = (0, 1)
WINDOW_2_IDS = (2, 3, 4, 5)

# test_ids whose data are written to the CSV datalog.  The 3-way sweeps (0, 1)
# come last so the columns of older logs keep their position.
DATALOG_IDS = (2, 3, 4, 5, 0, 1)
# Derived from TEST_SEQUENCE — no need to maintain separately
DATALOG_ID_NAMES: Dict[int, str] = {k: TEST_SEQUENCE[k].mode for k in DATALOG_IDS}
