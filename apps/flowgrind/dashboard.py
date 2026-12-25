"""
apps/flowgrind/dashboard.py
--------------------------
Build dashboard.html — test results for the Flow Grind stand — from
results.csv and the raw logs in the log folder.

The page is one self-contained file: the data is embedded and it loads
nothing from the network, so it opens offline and can be mailed or copied.
It shows valves tested, first-pass yield, fails by test, a trend and
distribution per test against its limits, and every run with its raw curves.

Usage:
    python dashboard.py [--log-dir DIR] [--out FILE]

--out defaults to dashboard.html in the log folder.  Raw logs without rows in
results.csv are not shown: run backfill.py to add them.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from xyplotter.datalog import TIMESTAMP_FORMAT, load_raw_log, load_results, parse_log_name

from .config import config
from .results import RESULT_TESTS

TEMPLATE = Path(__file__).resolve().parent / "dashboard_template.html"
MAX_CURVE_POINTS = 600          # longer raw curves are thinned for the page

# Raw curve charts in the run view: (mode, title, y axis).
CURVE_MODES = (
    ("3way-C1", "3-Way C1 (AB sweep)", "flow, gpm"),
    ("3way-C2", "3-Way C2 (CD sweep)", "flow, gpm"),
    ("4wayLap", "4-Way lap", "flow, gpm"),
    ("NoLoad",  "No Load", "pressure, psi"),
    ("PG",      "PG", "pressure, psi"),
    ("Leak",    "Leak", "flow, gpm"),
)
# Per test in results.csv: the curve it comes from, whether it is a lap value
# (scaled by hardware.scale_factor["X"]), whether config.yaml gives it a limit, and a
# note shown on its card.
TEST_INFO = {
    "3-Way C1":    {"mode": "3way-C1", "lap": True},
    "3-Way C2":    {"mode": "3way-C2", "lap": True},
    "4-Way":       {"mode": "4wayLap", "lap": True, "limited": True,
                    "note": "config.yaml comments these limits “warning only”, but the app uses them for PASS/FAIL."},
    "No Load Max": {"mode": "NoLoad", "limited": True},
    "No Load Min": {"mode": "NoLoad", "limited": True},
    "PG":          {"mode": "PG", "limited": True,
                    "note": f"|slope|, as the results box shows it. The app compares limits.pressure_gain_min "
                            f"({config.limits.pressure_gain_min:g}) with the slope before dividing it by 1000, so the "
                            f"limit on this value is {config.limits.pressure_gain_min / 1000:g}."},
    "Leak":        {"mode": "Leak", "limited": True},
}


def _float(text: str) -> Optional[float]:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _bool(text: str) -> Optional[bool]:
    text = (text or "").strip().lower()
    return True if text == "true" else False if text == "false" else None


def _time(text: str) -> Optional[datetime]:
    text = (text or "").strip()
    for parse in (lambda t: datetime.strptime(t, TIMESTAMP_FORMAT), datetime.fromisoformat):
        try:
            return parse(text)
        except ValueError:
            pass
    return None


def _thin(xy: np.ndarray) -> List[List[float]]:
    """[[x...], [y...]] for the page: at most MAX_CURVE_POINTS, 6 significant digits."""
    if len(xy) > MAX_CURVE_POINTS:
        idx = np.unique(np.linspace(0, len(xy) - 1, MAX_CURVE_POINTS).round().astype(int))
        xy = xy[idx]
    return [[float(f"{v:.6g}") for v in xy[:, 0]], [float(f"{v:.6g}") for v in xy[:, 1]]]


def collect(log_dir: str) -> Dict:
    """Everything the page shows, as JSON-ready data; prints what it skipped."""
    results_path = os.path.normpath(os.path.join(log_dir, config.logging.results_file_name))
    rows = load_results(results_path)

    tests = list(RESULT_TESTS) + sorted({r.get("test", "") for r in rows} - set(RESULT_TESTS) - {""})
    test_index = {name: i for i, name in enumerate(tests)}
    units: Dict[str, str] = {}

    runs: Dict[str, Dict] = {}
    bad_rows = 0
    for row in rows:
        run_id, test = row.get("run_id", ""), row.get("test", "")
        stamp = _time(row.get("timestamp", ""))
        if not run_id or not test or stamp is None:
            bad_rows += 1
            continue
        units.setdefault(test, row.get("unit", ""))
        run = runs.setdefault(run_id, {
            "id": run_id, "pn": row.get("part_number", ""), "sn": row.get("serial_number", ""),
            "stand": row.get("test_stand", ""), "times": [], "sims": [], "srcs": set(), "res": [],
        })
        run["times"].append(stamp)
        run["sims"].append(_bool(row.get("simulated", "")))
        run["srcs"].add(row.get("source", ""))
        run["res"].append([
            test_index[test], _float(row.get("value", "")), _bool(row.get("passed", "")),
            _float(row.get("lower_limit", "")), _float(row.get("upper_limit", "")), stamp.isoformat(),
        ])

    curves: Dict[str, Dict] = {}
    missing_raw = []
    for run_id, run in runs.items():
        sims = run.pop("sims")
        # One simulated row makes the run simulated; it is real only if every row says so.
        run["sim"] = True if True in sims else False if sims and all(s is False for s in sims) else None
        run["src"] = "app" if "app" in run.pop("srcs") else "recomputed"
        run["t"] = min(run.pop("times")).isoformat()
        path = os.path.join(log_dir, run_id)
        run["raw"] = os.path.isfile(path)
        if not run["raw"]:
            missing_raw.append(run_id)
            continue
        try:
            raw = load_raw_log(path)
        except (OSError, ValueError) as exc:
            print(f"  ! {run_id}: raw log can't be read ({exc}); results shown without curves")
            continue
        curves[run_id] = {mode: _thin(xy) for mode, xy in raw.items()}

    # Raw logs with no results rows: point at backfill.py.
    not_in_results = [
        name for name in os.listdir(log_dir)
        if parse_log_name(name) and name not in runs and os.path.getsize(os.path.join(log_dir, name)) > 0
    ]

    print(f"{len(rows)} result rows, {len(runs)} runs from {results_path}")
    if bad_rows:
        print(f"  ! {bad_rows} row(s) without run_id, test or a readable timestamp were skipped")
    if missing_raw:
        print(f"  ! {len(missing_raw)} run(s) have no raw log in the folder (no curves): {', '.join(missing_raw[:5])}"
              + (" ..." if len(missing_raw) > 5 else ""))
    if not_in_results:
        print(f"  ! {len(not_in_results)} raw log(s) have no rows in results.csv and are not shown; "
              f"backfill.py adds the ones it can and lists why it skips the rest")

    limited = {r[0] for run in runs.values() for r in run["res"] if r[2] is not None}
    return {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "source": {"resultsFile": results_path, "rows": len(rows)},
        "scaleX": config.hardware.scale_factor["X"],
        "tests": [
            {"name": name, "unit": units.get(name, ""), "mode": TEST_INFO.get(name, {}).get("mode", ""),
             "lap": TEST_INFO.get(name, {}).get("lap", False), "note": TEST_INFO.get(name, {}).get("note"),
             "limited": i in limited or TEST_INFO.get(name, {}).get("limited", False)}
            for i, name in enumerate(tests)
        ],
        "curveModes": [{"mode": m, "title": t, "y": y} for m, t, y in CURVE_MODES],
        "runs": sorted(runs.values(), key=lambda r: r["t"]),
        "curves": curves,
    }


def render(data: Dict) -> str:
    """The page, with *data* embedded as JSON."""
    payload = json.dumps(data, separators=(",", ":"), allow_nan=False, ensure_ascii=False)
    payload = payload.replace("<", "\\u003c")        # can't close the <script> it sits in
    html = TEMPLATE.read_text(encoding="utf-8")
    assert html.count("__DASHBOARD_DATA__") == 1
    return html.replace("__DASHBOARD_DATA__", payload)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log-dir", default=config.logging.datalog_path, help="folder with results.csv and the raw logs (default: %(default)s)")
    ap.add_argument("--out", help="HTML file to write (default: dashboard.html in the log folder)")
    args = ap.parse_args(argv)
    if not os.path.isdir(args.log_dir):
        print(f"Log folder not found: {args.log_dir}", file=sys.stderr)
        return 2

    html = render(collect(args.log_dir))
    out = os.path.normpath(args.out or os.path.join(args.log_dir, "dashboard.html"))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(html)
    print(f"Wrote {out} ({len(html) / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
