"""
apps/flowgrind/profile.py
-------------------------
The Test Profile chart: the live sweep's commanded spool position against
time, laid out like a motion profile on a scope (time across, position up),
with the null band shaded.  Shown on a ChartPage in the dock pane, for the
test chosen in the main window's selector.  While a test runs, track_measured
draws the measured position over the plan and a "now" line at the current
time, also when the sweep replays a sim CSV (on the live sweep's clock, so it
follows the plan).
"""

from __future__ import annotations

from typing import Callable, List, Sequence, Tuple

import numpy as np
from matplotlib.axes import Axes

from xyplotter.window import GREY, INK, PLOT_BG, RED

from .config import config
from .hardware import sim_replay_profile

_TRACK = "measured"          # gid of the measured line, its end marker and the "now" line
SweepProfile = Callable[[str], Tuple[np.ndarray, np.ndarray]]   # mode -> (time, position)


def _describe(t: np.ndarray, x: np.ndarray) -> str:
    if len(x) == 0:
        return "no samples"
    return (f"{len(x)} points · {t[-1] - t[0]:.2f} s · "
            f"spool {x.min():.3g} … {x.max():.3g} in")


def _count(t: np.ndarray) -> str:
    return f" · {len(t)} steps · {t[-1] - t[0]:.2f} s" if len(t) else ""


def draw_test_profile(ax: Axes, tid: int, sweep_profile: SweepProfile) -> List[str]:
    """Draw test *tid*'s live sweep plan on *ax*: time (x) against spool
    position (y), with the null band shaded and the stroke marked.  Returns
    lines of description (plain text): the chart's title, then details.  The
    legend gives the plan's steps and duration."""
    cfg = config.tests.test_sequence[tid]
    band, stroke = config.sweep.lap_null_band, config.hardware.stroke
    ax.clear()
    ax.set_facecolor(PLOT_BG)
    ax.axhspan(-band, band, color=GREY, alpha=0.15, linewidth=0, label=f"Null band ±{band:g} in")
    ax.axhline(0, color=GREY, linewidth=0.8)
    for sign in (1, -1):
        ax.axhline(sign * stroke, color=GREY, linestyle="--", linewidth=1,
                   label=f"±Stroke {stroke:g} in" if sign > 0 else None)

    lines = [f"{cfg.title} · ID {tid} · {cfg.mode}"]
    try:
        t, x = sweep_profile(cfg.mode)
        ax.plot(t, x, color=INK, linewidth=1.2, label=f"Plan (commanded){_count(t)}")
        lines.append(f"Live sweep: {_describe(t, x)}")
    except Exception as exc:
        lines.append(f"Live sweep: not available ({exc})")

    # A line drawn right after clear() keeps the previous test's data range,
    # so recompute the limits from what is drawn now.
    ax.relim()
    ax.autoscale_view()
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Spool Position (in)")
    ax.legend(loc="lower left", fontsize=8, frameon=True, facecolor=PLOT_BG, edgecolor="none", framealpha=0.9)
    return lines


def track_measured(ax: Axes, tid: int, positions: Sequence[float],
                   sweep_profile: SweepProfile, replayed: bool) -> None:
    """Show test *tid*'s measured spool *positions* so far on its chart: a
    red line with a dot at the latest one, and a "now" line at its time.
    Sample n is drawn at the n-th time of the profile being run (the sim
    replay if *replayed*, else the live sweep), so the now line shows how far
    through the plan the test is."""
    drawn = [line for line in ax.lines if line.get_gid() == _TRACK]
    if not positions:
        for line in drawn:
            line.set_data([], [])
        return
    step = config.tests.test_sequence[tid]
    times = (sim_replay_profile(step.sim_file, step.mode) if replayed else sweep_profile(step.mode))[0]
    n = min(len(times), len(positions))
    t, x = times[:n], positions[:n]
    if not drawn:
        drawn = [ax.plot([], [], color=RED, linewidth=2.5, gid=_TRACK, label="Measured")[0],
                 ax.plot([], [], color=RED, marker="o", markersize=8, gid=_TRACK, zorder=5)[0],
                 ax.axvline(0, color=RED, linewidth=0.8, linestyle=":", gid=_TRACK, zorder=1)]
        ax.legend(loc="lower left", fontsize=8, frameon=True, facecolor=PLOT_BG, edgecolor="none", framealpha=0.9)
    drawn[0].set_data(t, x)
    drawn[1].set_data(t[-1:], x[-1:])
    drawn[2].set_xdata([t[-1], t[-1]])
    ax.relim()
    ax.autoscale_view()
