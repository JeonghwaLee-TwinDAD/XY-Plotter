"""
apps/flowgrind/profile.py
-------------------------
The Test Profile chart: spool position vs. time for each test — the live
sweep's commanded profile and the replayed sim CSV.  Shown on
a ChartPage in the dock pane, for the test chosen in the main window's selector.
While a test runs, track_measured shows the spool's progress on it.
"""

from __future__ import annotations

from typing import Callable, List, Sequence, Tuple

import numpy as np
from matplotlib.axes import Axes

from xyplotter.window import BLUE, GREEN, GREY, INK, PLOT_BG, RED

from .config import config
from .hardware import sim_replay_profile

_TRACK = "measured"          # gid of the progress line and its end marker
SweepProfile = Callable[[str], Tuple[np.ndarray, np.ndarray]]   # mode -> (time, position)


def _describe(t: np.ndarray, x: np.ndarray) -> str:
    if len(x) == 0:
        return "no samples"
    return (f"{len(x)} points · {t[-1]:.2f} s · "
            f"spool {x.min():.3g} … {x.max():.3g} in")


def draw_test_profile(ax: Axes, tid: int, sweep_profile: SweepProfile) -> List[str]:
    """Draw test *tid*'s spool position vs. time on *ax*; returns lines of
    description (plain text) for the window's info label."""
    cfg = config.tests.test_sequence[tid]
    ax.clear()
    ax.set_facecolor(PLOT_BG)
    ax.axhline(0, color=GREY, linewidth=0.8)
    for sign in (1, -1):
        ax.axhline(sign * config.hardware.stroke, color=GREY, linestyle="--", linewidth=1,
                   label="±Stroke (config)" if sign > 0 else None)

    lines = [f"ID {tid} · Mode {cfg.mode}"]
    try:
        t, x = sweep_profile(cfg.mode)
        ax.plot(t, x, color=BLUE, linewidth=1.8, label="Live sweep (commanded)")
        lines.append(f"Live sweep: {_describe(t, x)}")
    except Exception as exc:
        lines.append(f"Live sweep: not available ({exc})")
    try:
        t, x = sim_replay_profile(cfg.sim_file)
        ax.plot(t, x, color=GREEN, linewidth=1.5, marker="o", markersize=2.5,
                label="Sim replay (CSV)")
        lines.append(f"Sim replay ({cfg.sim_file}): {_describe(t, x)}")
    except OSError as exc:
        lines.append(f"Sim replay ({cfg.sim_file}): cannot load ({exc})")

    # An axhline right after clear() keeps the previous test's x data range,
    # so recompute the limits from what is drawn now.
    ax.relim()
    ax.autoscale_view()
    ax.set_title(cfg.title, fontsize=10, color=INK)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Spool Position (in)")
    ax.legend(loc="best", fontsize=8, frameon=False)
    return lines


def track_measured(ax: Axes, tid: int, positions: Sequence[float],
                   sweep_profile: SweepProfile, replayed: bool) -> None:
    """Show test *tid*'s measured spool *positions* so far on its chart: a
    red line with a dot at the latest one.  Sample n is drawn at the n-th
    time of the profile being run (the sim replay if *replayed*, else the
    live sweep), so the dot shows how far through the profile the test is."""
    drawn = [line for line in ax.lines if line.get_gid() == _TRACK]
    if not positions:
        for line in drawn:
            line.set_data([], [])
        return
    step = config.tests.test_sequence[tid]
    times = (sim_replay_profile(step.sim_file) if replayed else sweep_profile(step.mode))[0]
    n = min(len(times), len(positions))
    t, x = times[:n], positions[:n]
    if not drawn:
        drawn = [ax.plot([], [], color=RED, linewidth=2.5, gid=_TRACK, label="Measured")[0],
                 ax.plot([], [], color=RED, marker="o", markersize=8, gid=_TRACK, zorder=5)[0]]
        ax.legend(loc="best", fontsize=8, frameon=False)
    drawn[0].set_data(t, x)
    drawn[1].set_data(t[-1:], x[-1:])
    ax.relim()
    ax.autoscale_view()
