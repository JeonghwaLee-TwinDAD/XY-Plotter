"""
apps/flowgrind/flowgrind.py
---------------------------
FlowGrind — the Flow Grind application, a child class of XYPlotter.

Adds to XYPlotter what is specific to flow-grinding spool valves:
the plot's axes (spool position vs. pressure and flow), the selector groups,
each test's analysis and annotations (_handle_*), its results.csv rows and
the dock pane's pages (Test Profile chart, config.yaml editor).
"""

from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np

from xyplotter.chart_page import ChartPage
from xyplotter.config_page import ConfigPage
from xyplotter.dock_pane import Page
from xyplotter.plotter import Selection, XYPlotter
from xyplotter.window import (
    BLUE,
    BLUE_SOFT,
    GREEN,
    GREEN_SOFT,
    GREY,
    INK,
    PANEL,
    PANEL_2,
    PURPLE,
    PURPLE_SOFT,
    RED,
    RED_SOFT,
    AxisSpec,
    PlotSpec,
)

from . import analysis as an
from .config import config, default_yaml_text, editable_config_path, parse_yaml_config
from .hardware import HardwareInterface
from .profile import draw_test_profile, track_measured
from .results import result_rows

# Tests plotted on the pressure (left) axis: No Load Drift and Pressure Gain.
_PRESSURE_IDS = frozenset({3, 4})


def plot_spec() -> PlotSpec:
    """Flow Grind's plot: spool position against pressure (left) and flow (right)."""
    return PlotSpec(
        title="Flow Grind",
        x=AxisSpec("Spool Position", "in", config.hardware.stroke, "Spool Pos.", "{:.3f}", INK),
        left=AxisSpec("Pressure", "psi", config.hardware.supply_pressure, "Pressure", "{:.1f}", RED),
        right=AxisSpec("Flow", "gpm", config.hardware.flow_limit, "Flow", "{:.3f}", BLUE),
        left_series_ids=_PRESSURE_IDS,
        autoscale=config.display.autoscale,
        # Lap fit band guides at ±lap.lap_fit_band × hardware.flow_limit.
        right_guides=tuple(sign * config.hardware.flow_limit * frac
                           for frac in config.lap.lap_fit_band for sign in (1, -1)),
        quadrant_labels={"D": (0.95, 0.9), "B": (0.05, 0.9), "A": (0.95, 0.1), "C": (0.05, 0.1)},
        header_marker="Supply Press:",
    )


# Selector options in list order.  "All Sequence" does not run the 3-way tests.
SELECTIONS: Tuple[Selection, ...] = (
    Selection("3-Way Lap",     tuple(config.tests.window_1_ids), BLUE,   BLUE_SOFT),
    Selection("All Sequence",  tuple(config.tests.window_2_ids), GREY,   PANEL, show_steps=True),
    Selection("4-Way Lap",     (2,),                RED,    RED_SOFT),
    Selection("No Load Drift", (3,),                GREY,   PANEL_2),
    Selection("Pressure Gain", (4,),                GREEN,  GREEN_SOFT),
    Selection("Leakage",       (5,),                PURPLE, PURPLE_SOFT),
)

# 3-way lap test modes -> (control port, sweep), shown as e.g. "C1 (AB)".
_THREE_WAY_PORTS: Dict[str, Tuple[str, str]] = {"3way-C1": ("C1", "AB"), "3way-C2": ("C2", "CD")}
_STEP_LINE_EXTRA = 1.0   # x-units a lap reference line extends past each edge
# The two sides of a lap curve: (overlay name, color, marker).
_LAP_SIDES = (("up", BLUE, "o"), ("down", RED, "s"))


def _port_name(mode: str) -> str:
    port, sweep = _THREE_WAY_PORTS[mode]
    return f"{port} ({sweep})"


class FlowGrind(XYPlotter):
    """The Flow Grind spool-valve test system."""

    def __init__(self) -> None:
        self.supply_press: float = config.hardware.supply_pressure
        self._step_laps: Dict[str, an.StepLapResult] = {}   # 3-way lap per mode (C1, C2)
        self._profile_page = ChartPage(                     # shows the selected or running test
            "Test Profile",
            lambda ax, tid: draw_test_profile(ax, tid, self.hw.sweep_profile),
            self._track_profile)
        super().__init__(
            spec=plot_spec(),
            hw=HardwareInterface(),
            tests=config.tests.test_sequence,
            selections=SELECTIONS,
            part_number=config.part.part_number,
            test_stand=config.part.test_stand_number,
            log_dir=config.logging.datalog_path,
            raw_log_columns=config.datalog_id_names,
            results_file=config.logging.results_file_name,
            rows_for=result_rows,
            auto_serial_number=config.part.auto_serial_number,
            # 3-way results are shown temporarily so they don't clutter the
            # running text of the other tests.
            transient_modes=tuple(_THREE_WAY_PORTS),
        )

    # ------------------------------------------------------------------
    # XYPlotter hooks
    # ------------------------------------------------------------------

    def pane_pages(self) -> List[Page]:
        return [
            self._profile_page,
            ConfigPage(editable_config_path(), lambda text: parse_yaml_config(text)[1],
                       default_yaml_text()),
        ]

    def selection_changed(self, selection: Selection) -> None:
        if selection.test_ids:                   # a group shows its first test
            self._profile_page.select(selection.test_ids[0])

    def _track_profile(self, ax, tid: int) -> None:
        measured = self.window.series_data.get(tid, {"X": []})["X"]
        track_measured(ax, tid, measured, self.hw.sweep_profile, self.hw.replays_sweeps)

    def track_sweep(self, test_id: int, done: bool) -> None:
        self._profile_page.refresh(now=done)

    def reset_run_display(self) -> None:
        self._step_laps.clear()

    def prepare_display(self, test_id: int, mode: str) -> None:
        self._profile_page.select(test_id)       # the Test Profile page follows the run
        if mode == "Leak" and config.display.leak_display_zero:
            # Draw the leakage live with its lowest in-stroke point on 0 gpm
            # (the same baseline analyse_leakage measures from).
            self.window.zero_series_live(test_id, an.leak_baseline)

    def analyse(self, test_id: int, mode: str, data_xy: np.ndarray) -> str:
        if mode in _THREE_WAY_PORTS:
            return self._handle_lap_3way(test_id, mode, data_xy)
        if mode == "4wayLap":
            return self._handle_lap_4way(test_id, data_xy)
        if mode == "NoLoad":
            return self._handle_no_load(test_id, data_xy)
        if mode == "PG":
            return self._handle_pressure_gain(test_id, data_xy)
        if mode == "Leak":
            return self._handle_leakage(test_id, data_xy)
        return ""

    # ------------------------------------------------------------------
    # Per-mode analysis + annotation helpers
    # ------------------------------------------------------------------

    def _draw_lap_side(self, test_id: int, direction: str, reg: an.LapRegression,
                       color: str, marker: str, level: float) -> None:
        """Masked points, fitted line, and edge marker (where the line meets
        flow *level*) for one side of a lap curve."""
        ax  = self.window.right_ax
        pts = reg.masked_xy
        line, = ax.plot(
            pts[:, 0], pts[:, 1],
            marker=marker, markersize=4, color=color,
            linewidth=0, markerfacecolor="white", markeredgecolor=color,
        )
        self.window.add_overlay_series(
            f"mask_{direction}_{test_id}",
            pts[:, 0].tolist(), pts[:, 1].tolist(), line, owner=test_id,
        )

        m, b   = reg.slope, reg.intercept
        x_int  = reg.x_intercept_raw
        x_vals = np.array([min(pts[:, 0].min(), x_int), max(pts[:, 0].max(), x_int)])
        y_vals = m * x_vals + b
        fit_line, = ax.plot(x_vals, y_vals, color=INK, linestyle="--")
        self.window.add_overlay_series(
            f"fit_{direction}_{test_id}",
            x_vals.tolist(), y_vals.tolist(), fit_line, owner=test_id,
        )

        pt, = ax.plot([x_int], [level], marker=marker, color=color, markersize=6, linestyle="None")
        self.window.add_overlay_series(
            f"int_{direction}_{test_id}", [x_int], [float(level)], pt, owner=test_id,
        )

    def _draw_reference_line(self, test_id: int, x_a: float, x_b: float,
                             level: float) -> Tuple[float, float]:
        """Solid horizontal line at flow *level* through both lap edges,
        extended _STEP_LINE_EXTRA past each (the chart's reference line).
        Returns the edges as (lo, hi)."""
        lo, hi = sorted((x_a, x_b))
        xs = [lo - _STEP_LINE_EXTRA, hi + _STEP_LINE_EXTRA]
        ys = [level, level]
        line, = self.window.right_ax.plot(xs, ys, color=INK, linewidth=1.2)
        self.window.add_overlay_series(f"step_{test_id}", xs, ys, line, owner=test_id)
        return lo, hi

    def _handle_lap_4way(self, test_id: int, data_xy: np.ndarray) -> str:
        result = an.analyse_lap(data_xy)
        intercepts: Dict[str, float] = {}       # "<test_id>_up/down" -> inches
        for (direction, color, marker), reg in zip(_LAP_SIDES, (result.up, result.down)):
            if reg is None:
                continue
            self._draw_lap_side(test_id, direction, reg, color, marker, level=0)
            intercepts[f"{test_id}_{direction}"] = reg.x_intercept_inch

        if not {"2_up", "2_down"}.issubset(intercepts):
            return ""
        # Reference line at 0 gpm through both intercepts, as on the 3-way lap.
        self._draw_reference_line(test_id, result.up.x_intercept_raw, result.down.x_intercept_raw, 0.0)
        summary = an.summarise_4way(intercepts)
        self.log_result("4wayLap", summary)
        ann = self.window.right_ax.annotate(
            f"4Way Lap Distance: {summary.distance:.3g} in",
            xy=(summary.mid_x_raw, 0), xytext=(-60, 85),
            textcoords="offset points", ha="center", va="bottom", color=INK,
            arrowprops=dict(arrowstyle="->", color=INK),
        )
        self.annotate(ann, test_id)
        return summary.summary_text

    def _handle_lap_3way(self, test_id: int, mode: str, data_xy: np.ndarray) -> str:
        """
        One 3-way control port, read the way the flow-grind charts are:
        a reference line through the flat step, a tangent along each sloped
        side, and the lap measured between the tangents along the step line.
        With display.lap_display_shift the port is then drawn moved so its red (down)
        edge on the step line lands on (0, 0); the result is unchanged.
        """
        r = an.analyse_lap_at_step(data_xy)
        self._step_laps[mode] = r
        self.log_result(mode, r)

        for (direction, color, marker), reg in zip(_LAP_SIDES, (r.up, r.down)):
            if reg is not None:
                self._draw_lap_side(test_id, direction, reg, color, marker, level=r.step_flow)

        if r.measured:
            ax = self.window.right_ax
            lo, hi = self._draw_reference_line(test_id, r.x_neg_edge, r.x_pos_edge, r.step_flow)

            # C1 label above the step, C2 below, so the two never start stacked.
            above = mode == "3way-C1"
            ann = ax.annotate(
                f"{_THREE_WAY_PORTS[mode][0]} Lap: {r.lap_text}",
                xy=((lo + hi) / 2, r.step_flow),
                xytext=(0, 70 if above else -70), textcoords="offset points",
                ha="center", va="bottom" if above else "top", color=INK,
                arrowprops=dict(arrowstyle="->", color=INK),
            )
            self.annotate(ann, test_id)

            if config.display.lap_display_shift:
                dx, dy = -r.down.x_intercept_raw, -r.step_flow
                self.window.set_display_offset(test_id, dx, dy)
                print(f"[FlowGrind] {mode}: profile shifted by ({dx:+.3f}, {dy:+.3f}) for display "
                      f"(lap results use the raw profile).")

        if mode == "3way-C2":
            return an.summarise_3way({_port_name(m): self._step_laps.get(m) for m in _THREE_WAY_PORTS})
        return an.describe_step_lap(_port_name(mode), r)

    def _handle_no_load(self, test_id: int, data_xy: np.ndarray) -> str:
        r = an.analyse_no_load(data_xy, self.supply_press)
        self.log_result("NoLoad", r)

        # (label, anchor x, anchor y, color, label offset in points, text alignment)
        for label, x, y, color, dx, dy, ha in (
            (f"Max. No Load Drift: {int(r.max_pressure)} psi, {'PASS' if r.max_passed else 'FAIL'}",
             r.x_max, r.max_pressure - self.supply_press * 0.5, RED, 35, -45, "left"),
            (f"Min. No Load Drift: {int(r.min_pressure)} psi, {'PASS' if r.min_passed else 'FAIL'}",
             r.x_min, r.min_pressure - self.supply_press * 0.5, BLUE, 30, -60, "center"),  # toward A
        ):
            ann = self.window.ax.annotate(
                label, xy=(x, y), xytext=(dx, dy),
                textcoords="offset points", ha=ha,
                va="bottom" if dy > 0 else "top", color=color,
                arrowprops=dict(arrowstyle="->", color=color),
            )
            self.annotate(ann, test_id)

        return r.summary_text

    def _handle_pressure_gain(self, test_id: int, data_xy: np.ndarray) -> str:
        r = an.analyse_pressure_gain(data_xy, self.supply_press)
        self.log_result("PG", r)

        pg_line, = self.window.ax.plot(
            [r.x_raw_lo, r.x_raw_hi], [r.y_lo, r.y_hi],
            color=GREEN, linestyle="-", linewidth=3,
        )
        self.window.add_overlay_series(
            f"pg_slope_{test_id}",
            [float(r.x_raw_lo), float(r.x_raw_hi)],
            [float(r.y_lo),     float(r.y_hi)],
            pg_line,
        )

        ann = self.window.ax.annotate(
            f"PG Slope: {abs(r.slope_psi_per_thou):.2g} psi/thou",
            xy=(r.mid_x_raw, r.mid_y), xytext=(75, 30),       # right and up, toward D
            textcoords="offset points", ha="left", va="bottom", color=GREEN,
            arrowprops=dict(arrowstyle="->", color=GREEN),
        )
        self.annotate(ann, test_id)

        return r.summary_text

    def _handle_leakage(self, test_id: int, data_xy: np.ndarray) -> str:
        r = an.analyse_leakage(data_xy)
        self.log_result("Leak", r)

        ann = self.window.right_ax.annotate(
            f"Max Leakage: {r.max_leak:g} gpm",
            xy=(r.x_peak, r.y_peak), xytext=(-80, 10),        # left of the peak (mirrored across zero)
            textcoords="offset points", ha="right", va="bottom", color=PURPLE,
            arrowprops=dict(arrowstyle="->", color=PURPLE),
        )
        self.annotate(ann, test_id)

        # The measured flow can sit far off the flow axis (e.g. -14 gpm), so
        # the sweep and its label are drawn with the lowest point on 0 gpm:
        # the peak then shows the leakage directly.  It was already drawn
        # that way live (prepare_display); this fixes the final shift.
        if config.display.leak_display_zero:
            self.window.set_display_offset(test_id, 0.0, -r.y_min)
            print(f"[FlowGrind] Leak: curve drawn shifted by {-r.y_min:+.3f} gpm "
                  f"(lowest point on 0 gpm); result and logged data unchanged.")

        return r.summary_text
