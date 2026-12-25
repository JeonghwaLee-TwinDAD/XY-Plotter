"""
tpi.py
------
TPI — test program interface / orchestrator.

Responsibilities:
  • Own the test sequence (which IDs run under each cycle-menu selection).
  • Drive FlowGrindPlotter: load data, wait for acquisition, call sweep analysis.
  • Render analysis results back onto the plotter (annotations, text).
  • Log raw curves (DataLogger) and each test's results (ResultsLog) to CSV.

TPI does NOT reach into FlowGrindPlotter's internals; it uses the plotter's
public API exclusively (get_series_xy, add_overlay_series, add_annotation).
"""

from __future__ import annotations

import time
from typing import Dict, Optional, Tuple

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.widgets import Button

import analysis as an
from config import (
    AUTO_SERIAL_NUMBER,
    DATALOG_IDS,
    LAP_DISPLAY_SHIFT,
    LEAK_DISPLAY_ZERO,
    PART_NUMBER,
    SUPPLY_PRESSURE,
    TEST_SEQUENCE,
    TEST_STAND_NUMBER,
    WINDOW_1_IDS,
    WINDOW_2_IDS,
)
from datalogger import DataLogger, ResultsLog, RunInfo
from settings_dialog import show_settings_menu
from plotter import (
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
    FlowGrindPlotter,
    pin_axes_flush,
    recolor_button,
    style_button,
)
from hardware import HardwareInterface


# 3-way lap test modes -> (control port, sweep), shown as e.g. "C1 (AB)".
_THREE_WAY_PORTS: Dict[str, Tuple[str, str]] = {"3way-C1": ("C1", "AB"), "3way-C2": ("C2", "CD")}
_STEP_LINE_EXTRA = 1.0   # x-units a lap reference line extends past each edge
# The two sides of a lap curve: (overlay name, color, marker).
_LAP_SIDES = (("up", BLUE, "o"), ("down", RED, "s"))


def _port_name(mode: str) -> str:
    port, sweep = _THREE_WAY_PORTS[mode]
    return f"{port} ({sweep})"


# ---------------------------------------------------------------------------
# Custom Matplotlib Cycle Button Widget
# ---------------------------------------------------------------------------
# Tag colors: (ink color, soft tint background).
_TAG_STYLE: dict[str, tuple[str, str]] = {
    "3-Way Lap":     (BLUE,   BLUE_SOFT),
    "All Sequence":  (GREY,   PANEL),
    "4-Way Lap":     (RED,    RED_SOFT),
    "No Load Drift": (GREY,   PANEL_2),
    "Pressure Gain": (GREEN,  GREEN_SOFT),
    "Leakage":       (PURPLE, PURPLE_SOFT),
}
# Selector name for each test mode (shown while "All Sequence" runs it).
_SELECTOR_NAME: Dict[str, str] = {
    "3way-C1": "3-Way Lap", "3way-C2": "3-Way Lap", "4wayLap": "4-Way Lap",
    "NoLoad": "No Load Drift", "PG": "Pressure Gain", "Leak": "Leakage",
}


class CycleButton:
    """Cycles through test-sequence options, rendered as a colored tag chip
    (dot + colored label) matching the design-system TestTag.jsx look."""

    def __init__(self, ax: plt.Axes, options: tuple, initial: int = 0):
        self.options = options
        self.index = initial
        self.val = self.options[self.index]
        self.btn = Button(ax, self.val)
        self.btn.on_clicked(self._cycle)
        style_button(self.btn, fill=PANEL, text_color=INK)

        self.btn.label.set_ha("left")
        self.btn.label.set_position((0.18, 0.5))
        self.dot, = ax.plot([0.08], [0.5], marker="o", markersize=7,
                             transform=ax.transAxes, clip_on=False)

        self._apply_tag_style(self.val)

    def _apply_tag_style(self, name: str) -> None:
        ink, soft = _TAG_STYLE.get(name, (INK, PANEL))
        recolor_button(self.btn, fill=soft, text_color=ink)
        self.dot.set_color(ink)

    def show(self, name: str) -> None:
        """Display *name*, styled like that option, without changing the
        selection (``val``) — e.g. the test running inside "All Sequence"."""
        self.btn.label.set_text(name)
        self._apply_tag_style(name)
        self.btn.ax.figure.canvas.draw_idle()

    def restore(self) -> None:
        """Display the selected option again."""
        self.show(self.val)

    def _cycle(self, _event) -> None:
        self.index = (self.index + 1) % len(self.options)
        self.val = self.options[self.index]
        self.restore()


class TPI:
    """Test orchestrator for the Flow Grind spool-valve test system."""

    def __init__(self) -> None:
        self.supply_press: float = SUPPLY_PRESSURE
        self.part_number: str   = PART_NUMBER   # shown in the window title
        self.serial_number: str  = ""           # set by operator before postUUT()
        self._step_laps: Dict[str, an.StepLapResult] = {}   # 3-way lap per mode (C1, C2)
        self._is_executing: bool                 = False
        self._test_selector: Optional[CycleButton] = None

        # Running text for the info box; accumulates across all tests
        self._result_text: str = ""

        # A run is this session (one S/N): its results go to results.csv as
        # each test finishes, and its curves to one raw log at the end, both
        # under _run_id (the raw log's file name, fixed by the first result).
        self._results_log = ResultsLog()
        self._run_id: Optional[str] = None
        self._run_curves: Dict[int, Dict[str, list]] = {}   # test_id -> curve for the raw log
        self._finished_ids: set = set()                     # test_ids analysed this run

        self.plotter = self._make_plotter(update_interval=50)
        # Tag each reading on the Pressure/Flow cards with its test.
        self.plotter.series_labels = {tid: cfg.label for tid, cfg in TEST_SEQUENCE.items()}
        self.hw = HardwareInterface()
        # Between sweeps the indicators show live DAQ readings when the DAQ
        # is connected; otherwise they hold the last sweep values.
        self.plotter.idle_reader = self.hw.read_all_channels
        # Status lamp (toolbar): "DAQ Ready" when the DAQ is connected,
        # "DAQ Offline" otherwise, "Acquiring" while a sweep runs — each with
        # the hardware detail (device, where sweep data comes from).
        self.plotter.is_channels_ready = lambda: self.hw.daq_task is not None
        self.plotter.hardware_detail = self.hw.status_detail

    # ------------------------------------------------------------------
    # Plotter lifecycle helpers
    # ------------------------------------------------------------------

    def _make_plotter(self, update_interval: int) -> FlowGrindPlotter:
        p = FlowGrindPlotter(update_interval=update_interval)
        p.set_window_title(f"Flow Grind | Test Stand: {TEST_STAND_NUMBER}")
        p.set_part_info(self.part_number, self.serial_number)
        p.part_text.set_text(self._result_text)

        p.btn_run.on_clicked(self._on_restart)
        p.on_settings = self._open_settings
        p.fig.canvas.mpl_connect("close_event", self._on_window_close)
        p.fig.canvas.mpl_connect("key_press_event", self._on_key)

        # Align both buttons with the graph outline — right edge flush with
        # the axes' right spine, bottom edge a fixed gap above its top spine —
        # recomputed from the axes' own (fraction-based) position on every
        # resize, so the alignment holds at any window size. Same height as
        # the Spool Pos./Zero/P-N row so everything reads as one toolbar strip.
        pin_axes_flush(p.fig, p.btn_run.ax, width_px=90, height_px=34,
                       above=p.ax, gap_top_px=8)

        ax_cycle_btn = p.fig.add_axes([0.60, 0.86, 0.18, 0.05])
        pin_axes_flush(p.fig, ax_cycle_btn, width_px=180, height_px=34,
                       right_of=p.btn_run.ax, gap_right_px=8,
                       above=p.ax, gap_top_px=8)

        self._test_selector = CycleButton(
            ax_cycle_btn,
            ("3-Way Lap", "All Sequence", "4-Way Lap", "No Load Drift", "Pressure Gain", "Leakage")
        )

        return p

    def _open_settings(self) -> None:
        """Settings button: menu of Configuration (config.yaml editor; saved
        changes apply on the next start) and Test Profile (spool position
        vs. time).  Not while a test runs."""
        if self._is_executing:
            print("[Settings] not available while a test is running")
            return
        show_settings_menu(self.plotter.fig, self.plotter.btn_settings.ax, self.hw.sweep_profile,
                           plot_ax=self.plotter.ax)

    def _on_window_close(self, _event) -> None:
        self.postUUT()

    def _on_key(self, event) -> None:
        """Handle keyboard shortcuts mirroring button clicks."""
        key = str(getattr(event, "key", "") or "").lower()
        if key == "f8":
            self._on_restart(event)

    def _on_restart(self, _event) -> None:
        """Run all tests in the sequence when the operator clicks Start."""
        if not self.plotter.is_running or self._is_executing:
            return

        selection = self._test_selector.val if self._test_selector else "All Sequence"
        if selection == "3-Way Lap":
            group = WINDOW_1_IDS
        elif selection == "4-Way Lap":
            group = (2,)
        elif selection == "No Load Drift":
            group = (3,)
        elif selection == "Pressure Gain":
            group = (4,)
        elif selection == "Leakage":
            group = (5,)
        else:
            group = WINDOW_2_IDS

        self._keep_all_curves()           # Start clears the plot
        self.plotter.clear()
        self._result_text = ""
        self._step_laps.clear()
        self.plotter.part_text.set_text("")

        if not self.plotter.is_running:
            self.plotter.start()

        # During "All Sequence" the selector shows the test being run, then
        # goes back to "All Sequence" (finished or stopped).
        show_each = selection == "All Sequence" and self._test_selector is not None
        try:
            for tid in group:
                if not self.plotter.is_running or self.plotter.abort_event.is_set():
                    break
                if show_each:
                    self._test_selector.show(_SELECTOR_NAME[TEST_SEQUENCE[tid].mode])
                self.execute(tid)
        finally:
            if show_each:
                self._test_selector.restore()

        if self.plotter.is_running:
            self.plotter.set_ready()

    # ------------------------------------------------------------------
    # Test lifecycle (matches original LabVIEW convention)
    # ------------------------------------------------------------------

    def startup(self) -> None:
        """System-level initialisation (hardware power-on, self-test, etc.)."""
        self.hw.connect_daq()

    def preUUT(self) -> None:
        """Part-level setup before the first test run."""
        print(f"\n--- Flow Grind Setup | P/N: {self.part_number} ---")
        if AUTO_SERIAL_NUMBER:
            # SN + local time to the second: unique per session, and free of
            # "_" so the raw log's name stays {P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv.
            self.serial_number = time.strftime("SN%Y%m%d%H%M%S")
            print(f"Serial Number: {self.serial_number} (auto)")
        else:
            self.serial_number = input("Enter Serial Number: ").strip()
        self.plotter.set_part_info(self.part_number, self.serial_number)

    def execute(self, test_id: int) -> None:
        """
        Run a single test point identified by *test_id*.

        Loads data, waits for acquisition to complete, then runs the
        appropriate analysis and renders annotations on the plotter.
        """
        if test_id not in TEST_SEQUENCE:
            return

        cfg = TEST_SEQUENCE[test_id]
        self._is_executing = True
        try:
            title = f"{cfg.title} | Test Stand: {TEST_STAND_NUMBER}"
            self.plotter.set_window_title(title)
            self._prepare_display(test_id, cfg.mode)
            self._acquire(test_id, cfg.mode)
            if self.plotter.is_running:
                self._analyse_and_annotate(test_id, cfg.mode)
        finally:
            self._is_executing = False

    def postUUT(self) -> None:
        """Post-test teardown: save data, prompt operator, release fixture."""
        try:
            self._results_log.flush()     # rows a locked results.csv held back
            self._keep_all_curves()
            DataLogger().save(
                series_data=self._run_curves,
                part_number=self.part_number,
                serial_number=self.serial_number,
                file_name=self._run_id,
            )
        finally:
            # Release the DAQ even if saving the datalog fails.
            self.release()

    def release(self, quiet: bool = False) -> None:
        """Release the test-stand hardware (DAQ task).  Safe to call again."""
        self.hw.disconnect_daq(quiet=quiet)

    def _prepare_display(self, test_id: int, mode: str) -> None:
        """Per-mode display setup before the sweep starts."""
        if mode == "Leak" and LEAK_DISPLAY_ZERO:
            # Draw the leakage live with its lowest in-stroke point on 0 gpm
            # (the same baseline analyse_leakage measures from).
            self.plotter.zero_series_live(test_id, an.leak_baseline)

    # ------------------------------------------------------------------
    # Acquisition
    # ------------------------------------------------------------------

    def _acquire(self, test_id: int, mode: str) -> None:
        """Wait until acquisition is complete."""
        self.plotter.start()
        sweep_thread = self.hw.sweep_spool(test_id, mode, self.plotter.data_queue, self.plotter.abort_event)

        while sweep_thread.is_alive() or not self.plotter.data_queue.empty():
            if not self.plotter.is_running or self.plotter.abort_event.is_set():
                break
            self.plotter.wait(0.01)       # let the GUI run; redraws are paced by the plotter

    def _annotate(self, ann: plt.Annotation, test_id: int) -> None:
        """Tag a freshly-created annotation with its series and register it."""
        ann.series_id = test_id
        self.plotter.add_annotation(ann)

    # ------------------------------------------------------------------
    # Analysis dispatch and annotation
    # ------------------------------------------------------------------

    def _analyse_and_annotate(self, test_id: int, mode: str) -> None:
        """Run the correct analysis for *mode* and push results to the plotter."""
        data_xy = self.plotter.get_series_xy(test_id)
        if data_xy is None:
            return

        result_text = ""

        if mode in _THREE_WAY_PORTS:
            result_text = self._handle_lap_3way(test_id, mode, data_xy)

        elif mode == "4wayLap":
            result_text = self._handle_lap_4way(test_id, data_xy)

        elif mode == "NoLoad":
            result_text = self._handle_no_load(test_id, data_xy)

        elif mode == "PG":
            result_text = self._handle_pressure_gain(test_id, data_xy)

        elif mode == "Leak":
            result_text = self._handle_leakage(test_id, data_xy)

        self._append_result_text(result_text, mode)
        self._keep_curve(test_id, finished=True)
        # Re-check label clearance now that this test's labels and result
        # line are on the plot.
        self.plotter.arrange_annotations()

    # ------------------------------------------------------------------
    # Run logging (results.csv rows and the raw log's curves)
    # ------------------------------------------------------------------

    def _log_result(self, mode: str, result: an.AnalysisResult) -> None:
        """Append one finished test's measured values, limits and PASS/FAIL
        to results.csv.  A logging error is printed, never raised, so it
        can't stop the test or its results box."""
        if self._run_id is None:          # the run's raw log gets this name too
            self._run_id = DataLogger.file_name(self.part_number, self.serial_number)
        run = RunInfo(
            run_id=self._run_id, part_number=self.part_number,
            serial_number=self.serial_number, test_stand=TEST_STAND_NUMBER,
            simulated=self.hw.replays_sweeps,
        )
        try:
            self._results_log.append(mode, result, run)
        except Exception as exc:          # noqa: BLE001 — see docstring
            print(f"[TPI] {mode}: results not logged: {exc}")

    def _keep_curve(self, test_id: int, finished: bool) -> None:
        """Keep *test_id*'s curve for the run's raw log.  Every Start clears
        the plot, so otherwise the log would hold only the last Start's tests
        (never the 3-way sweeps, which "All Sequence" doesn't run).  A
        finished test's curve is replaced only by a later finished one; a
        partial one (stopped part-way) is kept only if the test never finished."""
        entry = self.plotter.series_data.get(test_id)
        if test_id not in DATALOG_IDS or not entry or not entry["X"]:
            return
        if finished or test_id not in self._finished_ids:
            self._run_curves[test_id] = {"X": list(entry["X"]), "Y": list(entry["Y"])}
        if finished:
            self._finished_ids.add(test_id)

    def _keep_all_curves(self) -> None:
        for test_id in DATALOG_IDS:
            self._keep_curve(test_id, finished=False)

    # ------------------------------------------------------------------
    # Per-mode analysis + annotation helpers
    # ------------------------------------------------------------------

    def _draw_lap_side(self, test_id: int, direction: str, reg: an.LapRegression,
                       color: str, marker: str, level: float) -> None:
        """Masked points, fitted line, and edge marker (where the line meets
        flow *level*) for one side of a lap curve."""
        ax  = self.plotter.flow_ax
        pts = reg.masked_xy
        line, = ax.plot(
            pts[:, 0], pts[:, 1],
            marker=marker, markersize=4, color=color,
            linewidth=0, markerfacecolor="white", markeredgecolor=color,
        )
        self.plotter.add_overlay_series(
            f"mask_{direction}_{test_id}",
            pts[:, 0].tolist(), pts[:, 1].tolist(), line, owner=test_id,
        )

        m, b   = reg.slope, reg.intercept
        x_int  = reg.x_intercept_raw
        x_vals = np.array([min(pts[:, 0].min(), x_int), max(pts[:, 0].max(), x_int)])
        y_vals = m * x_vals + b
        fit_line, = ax.plot(x_vals, y_vals, color=INK, linestyle="--")
        self.plotter.add_overlay_series(
            f"fit_{direction}_{test_id}",
            x_vals.tolist(), y_vals.tolist(), fit_line, owner=test_id,
        )

        pt, = ax.plot([x_int], [level], marker=marker, color=color, markersize=6, linestyle="None")
        self.plotter.add_overlay_series(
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
        line, = self.plotter.flow_ax.plot(xs, ys, color=INK, linewidth=1.2)
        self.plotter.add_overlay_series(f"step_{test_id}", xs, ys, line, owner=test_id)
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
        self._log_result("4wayLap", summary)
        ann = self.plotter.flow_ax.annotate(
            f"4Way Lap Distance: {summary.distance:.3g} in",
            xy=(summary.mid_x_raw, 0), xytext=(-60, 85),
            textcoords="offset points", ha="center", va="bottom", color=INK,
            arrowprops=dict(arrowstyle="->", color=INK),
        )
        self._annotate(ann, test_id)
        return summary.summary_text

    def _handle_lap_3way(self, test_id: int, mode: str, data_xy: np.ndarray) -> str:
        """
        One 3-way control port, read the way the flow-grind charts are:
        a reference line through the flat step, a tangent along each sloped
        side, and the lap measured between the tangents along the step line.
        With LAP_DISPLAY_SHIFT the port is then drawn moved so its red (down)
        edge on the step line lands on (0, 0); the result is unchanged.
        """
        r = an.analyse_lap_at_step(data_xy)
        self._step_laps[mode] = r
        self._log_result(mode, r)

        for (direction, color, marker), reg in zip(_LAP_SIDES, (r.up, r.down)):
            if reg is not None:
                self._draw_lap_side(test_id, direction, reg, color, marker, level=r.step_flow)

        if r.measured:
            ax = self.plotter.flow_ax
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
            self._annotate(ann, test_id)

            if LAP_DISPLAY_SHIFT:
                dx, dy = -r.down.x_intercept_raw, -r.step_flow
                self.plotter.set_display_offset(test_id, dx, dy)
                print(f"[TPI] {mode}: profile shifted by ({dx:+.3f}, {dy:+.3f}) for display "
                      f"(lap results use the raw profile).")

        if mode == "3way-C2":
            return an.summarise_3way({_port_name(m): self._step_laps.get(m) for m in _THREE_WAY_PORTS})
        return an.describe_step_lap(_port_name(mode), r)

    def _handle_no_load(self, test_id: int, data_xy: np.ndarray) -> str:
        r = an.analyse_no_load(data_xy, self.supply_press)
        self._log_result("NoLoad", r)

        # (label, anchor x, anchor y, color, label offset in points, text alignment)
        for label, x, y, color, dx, dy, ha in (
            (f"Max. No Load Drift: {int(r.max_pressure)} psi, {'PASS' if r.max_passed else 'FAIL'}",
             r.x_max, r.max_pressure - self.supply_press * 0.5, RED, 35, -45, "left"),
            (f"Min. No Load Drift: {int(r.min_pressure)} psi, {'PASS' if r.min_passed else 'FAIL'}",
             r.x_min, r.min_pressure - self.supply_press * 0.5, BLUE, 30, -60, "center"),  # toward A
        ):
            ann = self.plotter.ax.annotate(
                label, xy=(x, y), xytext=(dx, dy),
                textcoords="offset points", ha=ha,
                va="bottom" if dy > 0 else "top", color=color,
                arrowprops=dict(arrowstyle="->", color=color),
            )
            self._annotate(ann, test_id)

        return r.summary_text

    def _handle_pressure_gain(self, test_id: int, data_xy: np.ndarray) -> str:
        r = an.analyse_pressure_gain(data_xy, self.supply_press)
        self._log_result("PG", r)

        pg_line, = self.plotter.ax.plot(
            [r.x_raw_lo, r.x_raw_hi], [r.y_lo, r.y_hi],
            color=GREEN, linestyle="-", linewidth=3,
        )
        self.plotter.add_overlay_series(
            f"pg_slope_{test_id}",
            [float(r.x_raw_lo), float(r.x_raw_hi)],
            [float(r.y_lo),     float(r.y_hi)],
            pg_line,
        )

        ann = self.plotter.ax.annotate(
            f"PG Slope: {abs(r.slope_psi_per_thou):.2g} psi/thou",
            xy=(r.mid_x_raw, r.mid_y), xytext=(75, 30),       # right and up, toward D
            textcoords="offset points", ha="left", va="bottom", color=GREEN,
            arrowprops=dict(arrowstyle="->", color=GREEN),
        )
        self._annotate(ann, test_id)

        return r.summary_text

    def _handle_leakage(self, test_id: int, data_xy: np.ndarray) -> str:
        r = an.analyse_leakage(data_xy)
        self._log_result("Leak", r)

        ann = self.plotter.flow_ax.annotate(
            f"Max Leakage: {r.max_leak:g} gpm",
            xy=(r.x_peak, r.y_peak), xytext=(-80, 10),        # left of the peak (mirrored across zero)
            textcoords="offset points", ha="right", va="bottom", color=PURPLE,
            arrowprops=dict(arrowstyle="->", color=PURPLE),
        )
        self._annotate(ann, test_id)

        # The measured flow can sit far off the flow axis (e.g. -14 gpm), so
        # the sweep and its label are drawn with the lowest point on 0 gpm:
        # the peak then shows the leakage directly.  It was already drawn
        # that way live (_prepare_display); this fixes the final shift.
        if LEAK_DISPLAY_ZERO:
            self.plotter.set_display_offset(test_id, 0.0, -r.y_min)
            print(f"[TPI] Leak: curve drawn shifted by {-r.y_min:+.3f} gpm "
                  f"(lowest point on 0 gpm); result and logged data unchanged.")

        return r.summary_text

    # ------------------------------------------------------------------
    # Result text management
    # ------------------------------------------------------------------

    def _append_result_text(self, new_text: str, mode: str) -> None:
        if not new_text:
            return
        line = new_text.strip() + "\n"
        # 3-way results are shown temporarily (not persisted) so they don't
        # clutter the second window
        if mode in ("3way-C1", "3way-C2"):
            self.plotter.part_text.set_text(self._result_text + line)
        else:
            self._result_text += line
            # Test stand is in the window title; P/N and S/N are repeated here
            # so a saved plot image (which has no title bar) still records them.
            display = self._result_text + f"P/N: {self.part_number}, S/N: {self.serial_number or '—'}"
            self.plotter.part_text.set_text(display)
