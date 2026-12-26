"""
apps/flowgrind/profile.py
-------------------------
The Test Profile chart: spool position (across, as on the main graph) against
time (up) for each test — the live sweep's commanded profile and the replayed
sim CSV, both on the live sweep's clock (the replay's samples sit at the times
the live sweep reaches their positions).  Shown on a ChartPage in the dock pane, for the test chosen in the
main window's selector.
While a test runs, track_measured shows the spool's progress on it.
"""

from __future__ import annotations

from typing import Callable, List, Sequence, Tuple

import numpy as np
from matplotlib.axes import Axes

from xyplotter.window import BLUE, GREEN, GREY, PLOT_BG, RED

from .config import config
from .hardware import sim_replay_profile

_TRACK = "measured"          # gid of the progress line and its end marker
SweepProfile = Callable[[str], Tuple[np.ndarray, np.ndarray]]   # mode -> (time, position)


def _describe(t: np.ndarray, x: np.ndarray) -> str:
    if len(x) == 0:
        return "no samples"
    return (f"{len(x)} points · {t[-1] - t[0]:.2f} s · "
            f"spool {x.min():.3g} … {x.max():.3g} in")


def _count(t: np.ndarray) -> str:
    return f" · {len(t)} pts · {t[-1] - t[0]:.2f} s" if len(t) else ""


def draw_test_profile(ax: Axes, tid: int, sweep_profile: SweepProfile) -> List[str]:
    """Draw test *tid*'s spool position (x) against time (y) on *ax*; returns lines of
    description (plain text): the chart's title, then details.  The legend
    gives each curve's points and duration."""
    cfg = config.tests.test_sequence[tid]
    ax.clear()
    ax.set_facecolor(PLOT_BG)
    ax.axvline(0, color=GREY, linewidth=0.8)
    for sign in (1, -1):
        ax.axvline(sign * config.hardware.stroke, color=GREY, linestyle="--", linewidth=1,
                   label="±Stroke (config)" if sign > 0 else None)

    lines = [f"{cfg.title} · ID {tid} · {cfg.mode}"]
    try:
        t, x = sweep_profile(cfg.mode)
        ax.plot(x, t, color=BLUE, linewidth=1.8, label=f"Live sweep (commanded){_count(t)}")
        lines.append(f"Live sweep: {_describe(t, x)}")
    except Exception as exc:
        lines.append(f"Live sweep: not available ({exc})")
    try:
        t, x = sim_replay_profile(cfg.sim_file, cfg.mode)
        ax.plot(x, t, color=GREEN, linewidth=1.5, marker="o", markersize=2.5,
                label=f"Sim replay (CSV){_count(t)}")
        lines.append(f"Sim replay ({cfg.sim_file}): {_describe(t, x)}")
    except OSError as exc:
        lines.append(f"Sim replay ({cfg.sim_file}): cannot load ({exc})")

    # An axvline right after clear() keeps the previous test's y data range,
    # so recompute the limits from what is drawn now.
    ax.relim()
    ax.autoscale_view()
    ax.set_xlabel("Spool Position (in)")
    ax.set_ylabel("Time (s)")
    ax.legend(loc="upper right", fontsize=8, frameon=False)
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
    times = (sim_replay_profile(step.sim_file, step.mode) if replayed else sweep_profile(step.mode))[0]
    n = min(len(times), len(positions))
    t, x = times[:n], positions[:n]
    if not drawn:
        drawn = [ax.plot([], [], color=RED, linewidth=2.5, gid=_TRACK, label="Measured")[0],
                 ax.plot([], [], color=RED, marker="o", markersize=8, gid=_TRACK, zorder=5)[0]]
        ax.legend(loc="upper right", fontsize=8, frameon=False)
    drawn[0].set_data(x, t)
    drawn[1].set_data(x[-1:], t[-1:])
    ax.relim()
    ax.autoscale_view()
