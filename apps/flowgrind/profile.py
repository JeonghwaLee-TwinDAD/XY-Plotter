"""
apps/flowgrind/profile.py
-------------------------
The Test Profile chart: spool position vs. time for each test — the live
sweep's commanded profile and the replayed sim CSV.  Shown by
xyplotter.settings_ui.open_chart_window from the settings menu.
"""

from __future__ import annotations

from typing import Callable, List, Tuple

import numpy as np
from matplotlib.axes import Axes

from xyplotter.plotter import BLUE, GREEN, GREY, INK, PLOT_BG

from .config import STROKE, TEST_SEQUENCE
from .hardware import sim_replay_profile

SweepProfile = Callable[[str], Tuple[np.ndarray, np.ndarray]]   # mode -> (time, position)


def test_choices() -> List[Tuple[int, str]]:
    """(test_id, name) for the chart window's picker."""
    return [(tid, f"{cfg.label}  ·  {cfg.title}") for tid, cfg in TEST_SEQUENCE.items()]


def _describe(t: np.ndarray, x: np.ndarray) -> str:
    if len(x) == 0:
        return "no samples"
    return (f"{len(x)} points · {t[-1]:.2f} s · "
            f"spool {x.min():.3g} … {x.max():.3g} in")


def draw_test_profile(ax: Axes, tid: int, sweep_profile: SweepProfile) -> List[str]:
    """Draw test *tid*'s spool position vs. time on *ax*; returns lines of
    description (plain text) for the window's info label."""
    cfg = TEST_SEQUENCE[tid]
    ax.clear()
    ax.set_facecolor(PLOT_BG)
    ax.axhline(0, color=GREY, linewidth=0.8)
    for sign in (1, -1):
        ax.axhline(sign * STROKE, color=GREY, linestyle="--", linewidth=1,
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
