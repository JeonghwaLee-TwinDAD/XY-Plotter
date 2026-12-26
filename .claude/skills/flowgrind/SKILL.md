---
name: flowgrind
description: Change, run or verify the Flow Grind test-stand app (apps/flowgrind on the xyplotter framework). Use for any work on its tests, analysis, plot, settings windows, config.yaml, logs, backfill or dashboard, and to check that a change leaves the results unchanged.
---

# Flow Grind

CLAUDE.md has the architecture and the rules. This skill covers how to do the work and how to check it.

## Before you change anything

1. Read the files you will touch. The test logic is in `apps/flowgrind/`. Change `xyplotter/` only for something every app would need, and keep Flow Grind names, modes and limits out of it.
2. Point the app away from the real config and logs. Never run against `C:\_Data_Log` or edit `apps/flowgrind/config.yaml` to test something:
   ```powershell
   $env:FLOW_GRIND_DATALOG_PATH = "<scratch folder>"
   $env:FLOW_GRIND_CONFIG = "<scratch copy of config.yaml>"   # only if the test changes settings
   ```
   A copied config.yaml keeps `sim/...` paths relative to `apps/flowgrind/`, so it still finds the sim files.
3. If the change could move a number, a label or a log row, take a snapshot now (see [Verify](#verify)).

## Run it

Use the Python the user runs, the system Python 3.15 (`python` on PATH); there is no conda env on this PC:

```powershell
python main.py                    # from the repo root; same as -m apps.flowgrind
```

It needs numpy, matplotlib, PyQt6, scipy, pandas, pyyaml and nidaqmx. Without PyQt6 matplotlib falls back to Tk without a word, and the window and pane then behave differently, so check `matplotlib.get_backend()` is `qtagg` before testing anything visual. `main.py` opens a window and blocks until it is closed, so don't run it in the foreground or import `apps.flowgrind.__main__` in a check.

To drive the window without a screen, set `QT_QPA_PLATFORM=offscreen` and `QT_QPA_FONTDIR=C:/Windows/Fonts` before matplotlib is imported. Then build `FlowGrind()` and call `startup()`, `preUUT()`, `execute(test_id)` and `postUUT()` yourself. The test dropdown's menu blocks: use `_test_selector.select(name)` instead, or drive it from a `QTimer.singleShot` callback that finds `app.activePopupWidget()`. The dock pane does not block, but its "Discard changes?" question does. The offscreen screen is about 800 px wide and clamps window positions.

## Verify

**Results must not change unless the task is to change them.** Run the snapshot before and after, from the repo root:

```powershell
& $py .claude/skills/flowgrind/scripts/snapshot.py <scratch>/before.json
# ... make the change ...
& $py .claude/skills/flowgrind/scripts/snapshot.py <scratch>/after.json
& $py .claude/skills/flowgrind/scripts/compare.py <scratch>/before.json <scratch>/after.json
```

The snapshot runs "3-Way Lap" and "All Sequence" on the sim files at a 1000×560 window. It records:
- the results text
- the annotations
- the display offsets
- the overlays and point counts
- the results.csv rows (without run_id, timestamp or S/N)
- the raw log

Logs go to a temporary folder. Pass `--config` to use a scratch config. It needs `simulate_sweeps: true`.

- `identical` is the bar for a refactor.
- For an intended change, every difference listed must be one you expect; explain each one to the user.

Then check the parts the snapshot does not cover, as far as the change reaches:
- **Compile:** `& $py -m compileall -q xyplotter apps main.py backfill.py dashboard.py`
- **Backfill:** copy a snapshot's raw log into an empty folder and run `backfill.py --log-dir <folder>`. The recomputed values must equal the app's rows for the same tests, and the row is marked `simulated (replays a sim file)`.
- **Dashboard:** `dashboard.py --log-dir <logs> --out <scratch>/dash.html`. The page must load nothing from the network; the only URL in it should be the SVG namespace.
- **Dock pane:** run an offscreen script that toggles it (`_toggle_pane()`) and looks at both tabs.
  - It must unfold at the main window's right without shrinking or covering the graph (screen permitting), stay open while a test runs, and give the width back when folded. Test Profile must follow the dropdown and the running test.
  - Saving on the Configuration tab with a scratch `FLOW_GRIND_CONFIG` must write that file.

Say what you ran and what it showed. If something could not be run (real DAQ hardware, the Tk fallback), say so.

## Common tasks

**Add a test.** Follow the checklist in CLAUDE.md ("Adding a Flow Grind test"). Two places are easy to miss:
- `recompute` in backfill.py, or old logs get no rows.
- `CURVE_MODES` in dashboard.py, or the run view has no chart.

Add new raw-log columns after the existing ones in `logging.datalog_ids`, and add results.csv *rows*, never columns.

**Add a setting.** Add a key in config.yaml and one line, with its type, in that section's class in `apps/flowgrind/config.py`. The code reads it as `config.<section>.<key>`. A cross-check goes in `_check_tests`. Run a quick bad-value test through `parse_yaml_config(text)`; it should return the error, not raise.

**Change drawing or labels.** Do it in `FlowGrind._handle_*`:
- Register annotations with `self.annotate(ann, test_id)`.
- Register overlays with `self.window.add_overlay_series(..., owner=test_id)`, so display shifts and Clear handle them.
- Never draw a static guide as a line, because lines count toward autoscale.
- Display shifts move artists only. Analysis and logs keep raw values.

**Change the analysis.** Keep `analysis.py` pure (arrays in, result dataclass out). The app and backfill both call it, so a changed result shows up in both. Check the method against the domain reference in CLAUDE.md and `documents/SOURCES.md` (US5333112 for the lap).

## Don't

- Reorder raw-log columns, rename `RESULT_TESTS`, or change `RESULT_COLUMNS`. Old logs and the dashboard depend on them.
- Touch matplotlib artists from the sweep thread.
- Commit unless the user asks. `.vscode/settings.json` holds the user's own changes; leave it out.
