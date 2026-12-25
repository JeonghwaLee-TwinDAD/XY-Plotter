"""
apps/flowgrind/backfill.py
--------------------------
Add results.csv rows for raw logs written before the app logged results.

For each raw log ({P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv) that has no rows in
results.csv, the results are recomputed from the log's raw columns with the
same analysis.py functions the app uses (hardware.supply_pressure from config.yaml) and
appended with source = "recomputed".  Every file that is skipped is listed
with the reason.

simulated is set to True when a curve is a replay of the sim files (whole or
cut short) or repeats, bit for bit, a curve in another log — no real
measurement does that.  Otherwise it is left blank (not known).

Usage:
    python backfill.py [--log-dir DIR] [--test-stand NAME] [--dry-run]
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from xyplotter.datalog import (
    TIMESTAMP_FORMAT,
    RunInfo,
    append_result_rows,
    load_raw_log,
    load_results,
    parse_log_name,
)

from . import analysis as an
from .config import config
from .results import result_rows

_HERE = Path(__file__).resolve().parent
_MODE_LABEL = {cfg.mode: cfg.label for cfg in config.tests.test_sequence.values()}
# Recompute in the order the raw log stores the tests.
_MODE_ORDER = list(config.datalog_id_names.values())


def recompute(mode: str, data_xy: np.ndarray):
    """The analysis result the app computes for *mode* on *data_xy* (as in
    FlowGrind's _handle_* methods), or None where the app logs nothing."""
    if mode in ("3way-C1", "3way-C2"):
        return an.analyse_lap_at_step(data_xy)
    if mode == "4wayLap":
        lap = an.analyse_lap(data_xy)
        if lap.up is None or lap.down is None:       # the app shows no 4-way result then
            return None
        return an.summarise_4way({"2_up": lap.up.x_intercept_inch, "2_down": lap.down.x_intercept_inch})
    if mode == "NoLoad":
        return an.analyse_no_load(data_xy, config.hardware.supply_pressure)
    if mode == "PG":
        return an.analyse_pressure_gain(data_xy, config.hardware.supply_pressure)
    if mode == "Leak":
        return an.analyse_leakage(data_xy)
    return None


def load_sim_replays() -> Dict[str, np.ndarray]:
    """{mode: (x, y) samples} the app replays from the sim files for each test."""
    replays: Dict[str, np.ndarray] = {}
    for cfg in config.tests.test_sequence.values():
        path = _HERE / cfg.sim_file
        if not path.is_file():
            continue
        xy = pd.read_csv(path, float_precision="round_trip").iloc[:, :2]
        xy = xy.apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
        replays[cfg.mode] = xy[~np.isnan(xy).any(axis=1)]
    return replays


def replay_match(data_xy: np.ndarray, replay: Optional[np.ndarray]) -> Optional[str]:
    """"whole" if *data_xy* is exactly the sim replay, "partial" if it is the
    replay cut short (the run was stopped during this test), else None."""
    if replay is None:
        return None
    if data_xy.shape == replay.shape and np.array_equal(data_xy, replay):
        return "whole"
    if len(data_xy) < len(replay) and np.array_equal(data_xy, replay[: len(data_xy)]):
        return "partial"
    return None


def _fingerprint(data_xy: np.ndarray) -> str:
    return hashlib.sha1(np.ascontiguousarray(data_xy).tobytes()).hexdigest()


def backfill(log_dir: str, test_stand: str, dry_run: bool = False) -> int:
    results_path = os.path.normpath(os.path.join(log_dir, config.logging.results_file_name))
    logged = {row.get("run_id", "") for row in load_results(results_path)}
    replays = load_sim_replays()

    skipped: List[Tuple[str, str]] = []
    candidates = []                     # (name, part, serial, when, curves)
    for name in sorted(os.listdir(log_dir), key=str.lower):
        path = os.path.join(log_dir, name)
        if not name.lower().endswith(".csv") or name == config.logging.results_file_name or not os.path.isfile(path):
            continue
        size = os.path.getsize(path)
        parsed = parse_log_name(name)
        if parsed is None:
            skipped.append((name, "empty (0 bytes), older file-name format" if size == 0
                            else "name is not {P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv"))
        elif name in logged:
            skipped.append((name, "already in results.csv"))
        elif size == 0:
            skipped.append((name, "empty (0 bytes)"))
        else:
            try:
                curves = load_raw_log(path)
            except (OSError, ValueError) as exc:       # EmptyDataError is a ValueError
                skipped.append((name, f"can't be read as CSV: {exc}"))
                continue
            if not curves:
                skipped.append((name, "no data rows (header only, or every column empty)"))
            else:
                candidates.append((name, *parsed, curves))

    # Which runs each curve appears in, to spot curves repeated across logs.
    runs_with_curve: Dict[str, set] = defaultdict(set)
    for name, *_rest, curves in candidates:
        for xy in curves.values():
            runs_with_curve[_fingerprint(xy)].add(name)

    new_rows: List[Dict[str, str]] = []
    print(f"Backfilling {results_path}")
    for name, part, serial, when, curves in candidates:
        notes: List[str] = []
        evidence = set()
        for mode, xy in curves.items():
            match = replay_match(xy, replays.get(mode))
            if match:
                evidence.add("replays a sim file")
            elif len(runs_with_curve[_fingerprint(xy)]) > 1:
                evidence.add("same curve as another log")
        run = RunInfo(
            run_id=name, part_number=part, serial_number=serial, test_stand=test_stand,
            simulated=True if evidence else None, source="recomputed",
        )

        rows: List[Dict[str, str]] = []
        for mode in sorted(curves, key=lambda m: _MODE_ORDER.index(m) if m in _MODE_ORDER else 99):
            xy, label = curves[mode], _MODE_LABEL.get(mode, mode)
            replay = replays.get(mode)
            if replay_match(xy, replay) == "partial":
                notes.append(f"{label} not counted: stopped part-way ({len(xy)} of {len(replay)} replay points)")
                continue
            if mode not in _MODE_LABEL:
                notes.append(f"{mode}: unknown test, ignored")
                continue
            result = recompute(mode, xy)
            if result is None:
                notes.append(f"{label}: no lap fit, so no result (as in the app)")
                continue
            rows.extend(result_rows(mode, result, run, when.strftime(TIMESTAMP_FORMAT)))

        if not rows:
            skipped.append((name, "no finished test: " + "; ".join(notes)))
            continue
        new_rows.extend(rows)
        sim = f"simulated ({', '.join(sorted(evidence))})" if evidence else "simulated: not known"
        tests = ", ".join(r["test"] for r in rows)
        print(f"  + {name}: {len(rows)} row{'s' * (len(rows) != 1)} ({tests}); {sim}")
        for note in notes:
            print(f"      {note}")

    if skipped:
        print(f"\nSkipped {len(skipped)} file(s):")
        width = max(len(n) for n, _ in skipped)
        for name, reason in skipped:
            print(f"  - {name:<{width}}  {reason}")

    runs = len({r['run_id'] for r in new_rows})
    if dry_run:
        print(f"\nDry run: {len(new_rows)} rows for {runs} run(s) not written.")
    elif new_rows:
        append_result_rows(results_path, new_rows)
        print(f"\nAppended {len(new_rows)} rows for {runs} run(s) to {results_path}")
    else:
        print("\nNothing to add.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log-dir", default=config.logging.datalog_path, help="folder with the raw logs and results.csv (default: %(default)s)")
    ap.add_argument("--test-stand", default=config.part.test_stand_number,
                    help="test stand to record; raw logs don't store it (default: %(default)s from config.yaml)")
    ap.add_argument("--dry-run", action="store_true", help="list what would be added without writing results.csv")
    args = ap.parse_args(argv)
    if not os.path.isdir(args.log_dir):
        print(f"Log folder not found: {args.log_dir}", file=sys.stderr)
        return 2
    return backfill(args.log_dir, args.test_stand, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
