"""
apps/flowgrind/results.py
-------------------------
What Flow Grind writes to results.csv for each test (rows for
xyplotter.datalog.ResultsLog), and the test names the dashboard groups by.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

from xyplotter.datalog import RunInfo, make_rows

from .config import config

# Test names in results.csv, in display order.  The dashboard groups by these,
# so keep them stable.
RESULT_TESTS: Tuple[str, ...] = (
    "3-Way C1", "3-Way C2", "4-Way", "No Load Max", "No Load Min", "PG", "Leak",
)
_LAP_TESTS = {"3way-C1": "3-Way C1", "3way-C2": "3-Way C2"}


def result_rows(mode: str, result, run: RunInfo, timestamp: str) -> List[Dict[str, str]]:
    """
    results.csv rows for one test's analysis result (an analysis.py result
    object): one row per measured value, with the limits from config.yaml
    and the PASS/FAIL the app decided.  *mode* is the tests.test_sequence mode.
    """
    limits = config.limits
    # (test, value, unit, lower limit, upper limit, passed)
    if mode in _LAP_TESTS:
        # No limit yet.  A lap that could not be measured is logged without a
        # value, as the results box shows "not measured".
        values = [(_LAP_TESTS[mode], result.lap_inch if result.measured else None, "in", None, None, None)]
    elif mode == "4wayLap":
        values = [("4-Way", result.distance, "in", limits.lab_displacement_min, limits.lab_displacement_max, result.passed)]
    elif mode == "NoLoad":
        values = [
            ("No Load Max", result.max_pressure, "psi", None, limits.no_load_drift_max, result.max_passed),
            ("No Load Min", result.min_pressure, "psi", limits.no_load_drift_min, None, result.min_passed),
        ]
    elif mode == "PG":
        # The results box shows |slope_psi_per_thou|.  The app passes when
        # |slope| >= limits.pressure_gain_min, comparing the slope *before* it is
        # divided by 1000 — so in the unit of this value the limit is
        # limits.pressure_gain_min / 1000.
        values = [("PG", abs(result.slope_psi_per_thou), "psi/thou", limits.pressure_gain_min / 1000, None, result.passed)]
    elif mode == "Leak":
        values = [("Leak", result.max_leak, "gpm", None, limits.leakage_max, result.passed)]
    else:
        raise ValueError(f"no results.csv rows defined for test mode {mode!r}")
    return make_rows(run, timestamp, values)
