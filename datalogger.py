"""
datalogger.py
-------------
DataLogger — writes acquired test data to timestamped CSV files.
ResultsLog — appends each test's measured values and PASS/FAIL to results.csv.

Isolated from TPI and FlowGrindPlotter so it can be unit-tested independently
and swapped for a database writer without touching test logic.
"""

from __future__ import annotations

import csv
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from config import (
    DATALOG_IDS,
    DATALOG_ID_NAMES,
    DATALOG_PATH,
    LAB_DISPLACEMENT_MAX,
    LAB_DISPLACEMENT_MIN,
    LEAKAGE_MAX,
    NO_LOAD_DRIFT_MAX,
    NO_LOAD_DRIFT_MIN,
    PRESSURE_GAIN_MIN,
    RESULTS_FILE_NAME,
)

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"      # results.csv timestamp column

# Raw log file name: {P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv (the S/N may contain "_").
_LOG_NAME = re.compile(r"^(?P<part>[^_]+)_(?P<serial>.*)_(?P<stamp>\d{8}_\d{6})\.csv$", re.IGNORECASE)


class DataLogger:
    """Export raw XY series to a timestamped CSV datalog."""

    @staticmethod
    def file_name(part_number: str, serial_number: str) -> str:
        """Raw log file name for a run starting now; also the run's run_id in results.csv."""
        return f"{part_number}_{serial_number}_{time.strftime('%Y%m%d_%H%M%S')}.csv"

    def save(
        self,
        series_data: Dict,
        part_number: str,
        serial_number: str,
        file_name: Optional[str] = None,
    ) -> str | None:
        """
        Collate the logged series, pad to equal length, write CSV.

        Args:
            series_data:   {test_id: {"X": [...], "Y": [...]}}, e.g. FlowGrindPlotter.series_data.
            part_number:   e.g. ``"28010712-105"``.
            serial_number: operator-entered serial; used in filename.
            file_name:     file name to write (the run_id its results were logged
                           under); default: DataLogger.file_name() for now.

        Returns:
            Absolute path of the written file, or None if no data available.
        """
        columns: Dict[str, list] = {}
        max_len = 0

        for raw_key in DATALOG_IDS:
            # Accept both int and str keys (belt-and-suspenders)
            entry = series_data.get(raw_key) or series_data.get(str(raw_key))
            if not entry:
                continue

            name = DATALOG_ID_NAMES[raw_key]
            x_data = list(entry["X"])
            y_data = list(entry["Y"])

            columns[f"{name}_X"] = x_data
            columns[f"{name}_Y"] = y_data
            max_len = max(max_len, len(x_data))

        if not columns:
            print("[DataLogger] No data to export.")
            return None

        # Pad shorter columns with NaN so DataFrame is rectangular
        for data in columns.values():
            deficit = max_len - len(data)
            if deficit > 0:
                data.extend([np.nan] * deficit)

        df = pd.DataFrame(columns)
        os.makedirs(DATALOG_PATH, exist_ok=True)
        filename  = file_name or self.file_name(part_number, serial_number)
        filepath  = os.path.join(DATALOG_PATH, filename)
        df.to_csv(filepath, index=False)
        print(f"[DataLogger] Saved -> {filepath}")
        return filepath


def parse_log_name(name: str) -> Optional[Tuple[str, str, datetime]]:
    """(part number, serial number, time) from a raw log's file name, or None
    if the name is not {P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv."""
    m = _LOG_NAME.match(name)
    if not m:
        return None
    try:
        when = datetime.strptime(m["stamp"], "%Y%m%d_%H%M%S")
    except ValueError:
        return None
    return m["part"], m["serial"], when


def load_raw_log(path: str) -> Dict[str, np.ndarray]:
    """
    The curves in one raw log: {mode: (N, 2) array of (x, y)}.

    Rows where x or y is missing are dropped (as FlowGrindPlotter.get_series_xy
    does), and modes with no data left are omitted, so logs written before a
    test was added to DATALOG_IDS still load.  Values are parsed round-trip
    exact, so analysis on them matches the app's.

    Raises pandas.errors.EmptyDataError for a 0-byte file, and OSError or
    ValueError for one that can't be read as CSV.
    """
    df = pd.read_csv(path, float_precision="round_trip")
    curves: Dict[str, np.ndarray] = {}
    for column in df.columns:
        mode = str(column)[:-2]
        if not str(column).endswith("_X") or f"{mode}_Y" not in df.columns:
            continue
        xy = np.column_stack([
            pd.to_numeric(df[column], errors="coerce").to_numpy(dtype=float),
            pd.to_numeric(df[f"{mode}_Y"], errors="coerce").to_numpy(dtype=float),
        ])
        xy = xy[~np.isnan(xy).any(axis=1)]
        if len(xy):
            curves[mode] = xy
    return curves


# ---------------------------------------------------------------------------
# Results log (results.csv) — long format: one row per measured value, so a
# new test adds rows, not columns.
# ---------------------------------------------------------------------------

RESULT_COLUMNS: Tuple[str, ...] = (
    "run_id", "timestamp", "part_number", "serial_number", "test_stand",
    "test", "value", "unit", "lower_limit", "upper_limit", "passed",
    "simulated", "source",
)

# Test names in results.csv, in display order.  The dashboard groups by these,
# so keep them stable.
RESULT_TESTS: Tuple[str, ...] = (
    "3-Way C1", "3-Way C2", "4-Way", "No Load Max", "No Load Min", "PG", "Leak",
)
_LAP_TESTS = {"3way-C1": "3-Way C1", "3way-C2": "3-Way C2"}


@dataclass(frozen=True)
class RunInfo:
    """What every results.csv row of one run shares."""
    run_id: str                     # the run's raw log file name
    part_number: str
    serial_number: str
    test_stand: str
    simulated: Optional[bool]       # None: not known (recomputed from an old log)
    source: str = "app"             # "app" or "recomputed"


def _cell(value) -> str:
    """results.csv text for a value: "" for None, True/False, floats exact."""
    if value is None:
        return ""
    if isinstance(value, (bool, np.bool_)):
        return str(bool(value))
    if isinstance(value, (float, np.floating, int)):
        return repr(float(value))
    return str(value)


def result_rows(mode: str, result, run: RunInfo, timestamp: str) -> List[Dict[str, str]]:
    """
    results.csv rows for one test's analysis result (an analysis.py result
    object): one row per measured value, with the limits from config.py and
    the PASS/FAIL the app decided.  *mode* is the TEST_SEQUENCE mode.
    """
    # (test, value, unit, lower limit, upper limit, passed)
    if mode in _LAP_TESTS:
        # No limit yet.  A lap that could not be measured is logged without a
        # value, as the results box shows "not measured".
        values = [(_LAP_TESTS[mode], result.lap_inch if result.measured else None, "in", None, None, None)]
    elif mode == "4wayLap":
        values = [("4-Way", result.distance, "in", LAB_DISPLACEMENT_MIN, LAB_DISPLACEMENT_MAX, result.passed)]
    elif mode == "NoLoad":
        values = [
            ("No Load Max", result.max_pressure, "psi", None, NO_LOAD_DRIFT_MAX, result.max_passed),
            ("No Load Min", result.min_pressure, "psi", NO_LOAD_DRIFT_MIN, None, result.min_passed),
        ]
    elif mode == "PG":
        # The results box shows |slope_psi_per_thou|.  The app passes when
        # |slope| >= PRESSURE_GAIN_MIN, comparing the slope *before* it is
        # divided by 1000 — so in the unit of this value the limit is
        # PRESSURE_GAIN_MIN / 1000.
        values = [("PG", abs(result.slope_psi_per_thou), "psi/thou", PRESSURE_GAIN_MIN / 1000, None, result.passed)]
    elif mode == "Leak":
        values = [("Leak", result.max_leak, "gpm", None, LEAKAGE_MAX, result.passed)]
    else:
        raise ValueError(f"no results.csv rows defined for test mode {mode!r}")

    return [
        {
            "run_id": run.run_id, "timestamp": timestamp,
            "part_number": run.part_number, "serial_number": run.serial_number,
            "test_stand": run.test_stand, "test": test, "value": _cell(value), "unit": unit,
            "lower_limit": _cell(lower), "upper_limit": _cell(upper), "passed": _cell(passed),
            "simulated": _cell(run.simulated), "source": run.source,
        }
        for test, value, unit, lower, upper, passed in values
    ]


def append_result_rows(path: str, rows: Iterable[Dict[str, str]]) -> None:
    """Append rows to results.csv at *path*, writing the header if the file is
    new.  Raises OSError if it can't be written (e.g. open in Excel) and
    ValueError if the existing file has different columns."""
    rows = list(rows)
    if not rows:
        return
    is_new = not os.path.exists(path) or os.path.getsize(path) == 0
    if not is_new:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            header = next(csv.reader(fh), [])
        if tuple(header) != RESULT_COLUMNS:
            raise ValueError(f"{path} has columns {header}, expected {list(RESULT_COLUMNS)}")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=RESULT_COLUMNS)
        if is_new:
            writer.writeheader()
        writer.writerows(rows)


def load_results(path: str) -> List[Dict[str, str]]:
    """All rows of results.csv at *path* as dicts of text ([] if there is no file)."""
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return [{k: (v or "") for k, v in row.items() if k} for row in csv.DictReader(fh)]


class ResultsLog:
    """
    Appends each finished test's results to results.csv.

    A row that can't be written (the file is open in Excel, say) is kept and
    written with the next test's rows, or by flush() when the run ends.
    """

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or os.path.join(DATALOG_PATH, RESULTS_FILE_NAME)
        self._pending: List[Dict[str, str]] = []

    def append(self, mode: str, result, run: RunInfo) -> None:
        """Log one test's analysis *result* for *run*, timestamped now."""
        self._pending.extend(result_rows(mode, result, run, time.strftime(TIMESTAMP_FORMAT)))
        self.flush()

    def flush(self) -> bool:
        """Write any rows not written yet.  False if some are still pending."""
        if not self._pending:
            return True
        try:
            append_result_rows(self.path, self._pending)
        except (OSError, ValueError) as exc:
            print(f"[ResultsLog] Could not write {self.path}: {exc}; "
                  f"{len(self._pending)} row(s) kept; will retry after the next test and on close.")
            return False
        print(f"[ResultsLog] {len(self._pending)} row(s) -> {self.path}")
        self._pending.clear()
        return True
