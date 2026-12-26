"""Run every Flow Grind test headless on the sim files and write what the app
produced as JSON: the results text, annotations, display shifts, overlays,
point counts, the results.csv rows and the raw log.

Take one snapshot before a change and one after, then compare them with
compare.py.  Run from anywhere; logs go to a temporary folder, never to
C:\\_Data_Log.

    python snapshot.py OUT.json [--config CONFIG.yaml]
"""
import argparse
import csv
import glob
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]          # .claude/skills/flowgrind/scripts -> repo

ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
ap.add_argument("out", help="JSON file to write")
ap.add_argument("--config", help="config.yaml to use (default: apps/flowgrind/config.yaml)")
args = ap.parse_args()

logs = tempfile.mkdtemp(prefix="flowgrind_snapshot_")
os.environ["FLOW_GRIND_DATALOG_PATH"] = logs
if args.config:
    os.environ["FLOW_GRIND_CONFIG"] = str(Path(args.config).resolve())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
sys.path.insert(0, str(REPO))
os.chdir(REPO)

import matplotlib  # noqa: E402
matplotlib.use("QtAgg")
from matplotlib.backends.qt_compat import QtWidgets  # noqa: E402

from apps.flowgrind.flowgrind import FlowGrind  # noqa: E402

prog = FlowGrind()
p = prog.window
p.fig.canvas.manager.window.resize(1000, 560)       # label placement depends on the window size
p.fig.canvas.manager.show()
QtWidgets.QApplication.processEvents()
prog.startup()
prog.preUUT()
if not prog.hw.replays_sweeps:
    prog.release(quiet=True)
    sys.exit("snapshot needs replayed sweeps: set hardware.simulate_sweeps: true")

snap = {"runs": []}
for selection in prog.selections:
    if selection.name not in ("3-Way Lap", "All Sequence"):
        continue                                    # these two cover every test
    p.clear()
    prog._result_text = ""
    prog.reset_run_display()
    p.part_text.set_text("")
    for tid in selection.test_ids:
        prog.execute(tid)
    snap["runs"].append({
        "selection": selection.name,
        "results_text": p.part_text.get_text().replace(prog.serial_number, "<SN>"),
        "annotations": sorted(a.get_text() for a in p.dynamic_annotations),
        "offsets": {str(k): [round(v, 9) for v in d] for k, d in sorted(p._display_offsets.items(), key=str)},
        "overlays": sorted(str(k) for k in p.lines if isinstance(k, str)),
        "series_points": {str(k): len(v["X"]) for k, v in p.series_data.items()},
    })
prog.postUUT()

rows = []
results = os.path.join(logs, "results.csv")
if os.path.isfile(results):
    with open(results, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            for k in ("run_id", "timestamp", "serial_number"):
                r.pop(k)
            rows.append(r)
snap["results_csv"] = rows
raw = [f for f in glob.glob(os.path.join(logs, "*.csv")) if not f.endswith("results.csv")]
snap["raw_log"] = open(raw[0], encoding="utf-8").read() if raw else None

with open(args.out, "w", encoding="utf-8") as fh:
    json.dump(snap, fh, indent=1)
print(f"snapshot: {len(rows)} results rows, annotations per run "
      f"{[len(r['annotations']) for r in snap['runs']]} -> {args.out}")
