"""
xyplotter/program.py
--------------------
TestProgram — the test orchestrator an XY-plotter application builds on.

Responsibilities:
  • Own the test sequence and the selector (which tests each Start runs).
  • Drive XYPlotter: acquire each test's sweep from the hardware, then hand
    the curve to the application's analyse() hook.
  • Keep the run's results text, log each test's results (ResultsLog) and
    the run's raw curves (DataLogger).
  • Follow the LabVIEW/TestStand lifecycle: startup → preUUT → execute (per
    test) → postUUT → release.

An application subclasses TestProgram and implements analyse() (analysis and
annotations for one finished test), and optionally prepare_display() and
settings_items().  TestProgram uses only XYPlotter's public API.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Protocol, Sequence, Tuple

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.widgets import Button

from .config import TestStep
from .datalog import DataLogger, ResultsLog, RowsFor, RunInfo
from .plotter import INK, PANEL, PlotSpec, XYPlotter, pin_axes_flush, recolor_button, style_button
from .settings_ui import MenuItem, show_settings_menu


class Hardware(Protocol):
    """What TestProgram needs from an application's test-stand hardware."""

    def connect(self) -> None: ...
    def disconnect(self, quiet: bool = False) -> None: ...

    @property
    def is_connected(self) -> bool: ...          # live idle readings available

    @property
    def replays_sweeps(self) -> bool: ...        # sweeps come from simulation files

    def status_detail(self) -> str: ...          # one line for the status lamp
    def read_idle(self) -> Tuple[float, float, float]: ...   # (x, left, right)

    def start_sweep(self, test_id: int, mode: str, data_queue: queue.Queue,
                    abort_event: threading.Event) -> threading.Thread:
        """Sweep on a thread that puts (test_id, x, y, left, right) on data_queue."""
        ...


@dataclass(frozen=True)
class Selection:
    """One selector option: the tests a Start runs, and its tag colors.

    With show_steps the selector shows, while each test runs, the name of
    the first option without show_steps that holds it (e.g. "All Sequence"
    shows "4-Way Lap", "No Load Drift", ...)."""
    name: str
    test_ids: Tuple[int, ...]
    ink: str = INK
    soft: str = PANEL
    show_steps: bool = False


# ---------------------------------------------------------------------------
# Selector widget
# ---------------------------------------------------------------------------

class CycleButton:
    """Cycles through options, rendered as a colored tag chip (dot + colored
    label) matching the design-system TestTag.jsx look."""

    def __init__(self, ax: plt.Axes, options: Sequence[str],
                 styles: Mapping[str, Tuple[str, str]], initial: int = 0):
        self.options = tuple(options)
        self.styles = dict(styles)            # name -> (ink color, soft tint background)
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
        ink, soft = self.styles.get(name, (INK, PANEL))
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


# ---------------------------------------------------------------------------
# Test program
# ---------------------------------------------------------------------------

class TestProgram:
    """Base test orchestrator: subclass it and implement analyse()."""

    def __init__(
        self,
        *,
        spec: PlotSpec,
        hw: Hardware,
        tests: Mapping[int, TestStep],
        selections: Sequence[Selection],
        part_number: str,
        test_stand: str,
        log_dir: str,
        raw_log_columns: Mapping[int, str],
        results_file: str,
        rows_for: RowsFor,
        auto_serial_number: bool = True,
        transient_modes: Sequence[str] = (),
        update_interval: int = 50,
    ) -> None:
        """
        Args:
            spec:            the plot's axes and look.
            hw:              the test-stand hardware.
            tests:           test_id -> TestStep (test_id is the series ID).
            selections:      the selector's options, in cycle order.
            part_number:     shown in the header and used in log names.
            test_stand:      shown in the window title and logged.
            log_dir:         folder for the raw logs and results_file.
            raw_log_columns: test_id -> raw log column stem, in column order.
            results_file:    results.csv file name in log_dir.
            rows_for:        an application's results.csv rows for one test.
            auto_serial_number: generate the S/N in preUUT instead of asking.
            transient_modes: modes whose result line shows only until the
                             next result (kept out of the running text).
        """
        if not selections:
            raise ValueError("TestProgram needs at least one selector option")
        self.spec = spec
        self.hw = hw
        self.tests = dict(tests)
        self.selections = tuple(selections)
        self.part_number: str = part_number
        self.serial_number: str = ""          # set in preUUT()
        self.test_stand = test_stand
        self.log_dir = log_dir
        self.raw_log_columns = dict(raw_log_columns)
        self.auto_serial_number = auto_serial_number
        self.transient_modes = frozenset(transient_modes)
        self._is_executing: bool = False
        self._test_selector: Optional[CycleButton] = None

        # Running text for the info box; accumulates across a Start's tests.
        self._result_text: str = ""

        # A run is this session (one S/N): its results go to results.csv as
        # each test finishes, and its curves to one raw log at the end, both
        # under _run_id (the raw log's file name, fixed by the first result).
        self._results_log = ResultsLog(os.path.join(log_dir, results_file), rows_for)
        self._run_id: Optional[str] = None
        self._run_curves: Dict[int, Dict[str, list]] = {}   # test_id -> curve for the raw log
        self._finished_ids: set = set()                     # test_ids analysed this run

        self.plotter = self._make_plotter(update_interval)
        # Tag each reading on the indicator cards with its test.
        self.plotter.series_labels = {tid: step.label for tid, step in self.tests.items()}
        # Between sweeps the indicators show live readings when the hardware
        # is connected; otherwise they hold the last sweep values.
        self.plotter.idle_reader = self.hw.read_idle
        # Status lamp: ready when connected, offline otherwise, acquiring
        # while a sweep runs — each with the hardware detail.
        self.plotter.is_channels_ready = lambda: self.hw.is_connected
        self.plotter.hardware_detail = self.hw.status_detail

    # ------------------------------------------------------------------
    # Application hooks
    # ------------------------------------------------------------------

    def analyse(self, test_id: int, mode: str, data_xy: np.ndarray) -> str:
        """Analyse a finished test's curve (columns x, y; raw values), draw
        its annotations and log its result (log_result).  Returns the line
        for the results box ("" for none)."""
        raise NotImplementedError

    def prepare_display(self, test_id: int, mode: str) -> None:
        """Per-test display setup before the sweep starts (optional)."""

    def settings_items(self) -> List[MenuItem]:
        """The settings menu's (label, action) items; none by default."""
        return []

    # ------------------------------------------------------------------
    # Plotter setup and events
    # ------------------------------------------------------------------

    def _window_title(self, title: str) -> str:
        return f"{title} | Test Stand: {self.test_stand}"

    def _make_plotter(self, update_interval: int) -> XYPlotter:
        p = XYPlotter(self.spec, update_interval=update_interval)
        p.set_window_title(self._window_title(self.spec.title))
        p.set_part_info(self.part_number, self.serial_number)
        p.part_text.set_text(self._result_text)

        p.btn_run.on_clicked(self._on_restart)
        p.on_settings = self._open_settings
        p.fig.canvas.mpl_connect("close_event", self._on_window_close)
        p.fig.canvas.mpl_connect("key_press_event", self._on_key)

        # Align Start with the graph outline — right edge flush with the
        # axes' right spine, bottom edge a fixed gap above its top spine —
        # recomputed on every resize, so the alignment holds at any window
        # size.  Same height as the indicator row so it reads as one strip.
        pin_axes_flush(p.fig, p.btn_run.ax, width_px=90, height_px=34,
                       above=p.ax, gap_top_px=8)

        ax_cycle_btn = p.fig.add_axes([0.60, 0.86, 0.18, 0.05])
        pin_axes_flush(p.fig, ax_cycle_btn, width_px=180, height_px=34,
                       right_of=p.btn_run.ax, gap_right_px=8,
                       above=p.ax, gap_top_px=8)

        self._test_selector = CycleButton(
            ax_cycle_btn,
            [s.name for s in self.selections],
            {s.name: (s.ink, s.soft) for s in self.selections},
        )
        return p

    def _open_settings(self) -> None:
        """Settings button: the application's menu.  Not while a test runs."""
        if self._is_executing:
            print("[Settings] not available while a test is running")
            return
        items = self.settings_items()
        if items:
            show_settings_menu(self.plotter.fig, self.plotter.btn_settings.ax, items)

    def _on_window_close(self, _event) -> None:
        self.postUUT()

    def _on_key(self, event) -> None:
        """Keyboard shortcuts mirroring button clicks (F8 = Start)."""
        key = str(getattr(event, "key", "") or "").lower()
        if key == "f8":
            self._on_restart(event)

    def _selection(self) -> Selection:
        name = self._test_selector.val if self._test_selector else self.selections[0].name
        return next((s for s in self.selections if s.name == name), self.selections[0])

    def _step_name(self, test_id: int) -> Optional[str]:
        """The selector name shown while *test_id* runs inside a group."""
        return next((s.name for s in self.selections
                     if not s.show_steps and test_id in s.test_ids), None)

    def _on_restart(self, _event) -> None:
        """Run the selected tests when the operator clicks Start."""
        if not self.plotter.is_running or self._is_executing:
            return

        selection = self._selection()
        self._keep_all_curves()           # Start clears the plot
        self.plotter.clear()
        self._result_text = ""
        self.reset_run_display()
        self.plotter.part_text.set_text("")

        if not self.plotter.is_running:
            self.plotter.start()

        # During a show_steps selection the selector shows the test being
        # run, then goes back to the selection (finished or stopped).
        show_each = selection.show_steps and self._test_selector is not None
        try:
            for tid in selection.test_ids:
                if not self.plotter.is_running or self.plotter.abort_event.is_set():
                    break
                name = self._step_name(tid) if show_each else None
                if name:
                    self._test_selector.show(name)
                self.execute(tid)
        finally:
            if show_each:
                self._test_selector.restore()

        if self.plotter.is_running:
            self.plotter.set_ready()

    def reset_run_display(self) -> None:
        """Called on each Start after the plot is cleared: drop per-Start
        state (optional)."""

    # ------------------------------------------------------------------
    # Test lifecycle (matches original LabVIEW convention)
    # ------------------------------------------------------------------

    def startup(self) -> None:
        """System-level initialisation (hardware power-on, self-test, etc.)."""
        self.hw.connect()

    def preUUT(self) -> None:
        """Part-level setup before the first test run."""
        print(f"\n--- {self.spec.title} Setup | P/N: {self.part_number} ---")
        if self.auto_serial_number:
            # SN + local time to the second: unique per session, and free of
            # "_" so the raw log's name stays {P/N}_{S/N}_{YYYYMMDD_HHMMSS}.csv.
            self.serial_number = time.strftime("SN%Y%m%d%H%M%S")
            print(f"Serial Number: {self.serial_number} (auto)")
        else:
            self.serial_number = input("Enter Serial Number: ").strip()
        self.plotter.set_part_info(self.part_number, self.serial_number)

    def execute(self, test_id: int) -> None:
        """
        Run a single test identified by *test_id*: acquire its sweep, then
        analyse it and render the results on the plotter.
        """
        step = self.tests.get(test_id)
        if step is None:
            return

        self._is_executing = True
        try:
            self.plotter.set_window_title(self._window_title(step.title))
            self.prepare_display(test_id, step.mode)
            self._acquire(test_id, step.mode)
            if self.plotter.is_running:
                self._analyse_and_annotate(test_id, step.mode)
        finally:
            self._is_executing = False

    def postUUT(self) -> None:
        """Post-test teardown: flush results, save the raw log, release."""
        try:
            self._results_log.flush()     # rows a locked results.csv held back
            self._keep_all_curves()
            DataLogger(self.log_dir, self.raw_log_columns).save(
                series_data=self._run_curves,
                part_number=self.part_number,
                serial_number=self.serial_number,
                file_name=self._run_id,
            )
        finally:
            # Release the hardware even if saving the datalog fails.
            self.release()

    def release(self, quiet: bool = False) -> None:
        """Release the test-stand hardware.  Safe to call again."""
        self.hw.disconnect(quiet=quiet)

    # ------------------------------------------------------------------
    # Acquisition and analysis
    # ------------------------------------------------------------------

    def _acquire(self, test_id: int, mode: str) -> None:
        """Run the sweep and wait until it has been fully plotted."""
        self.plotter.start()
        sweep_thread = self.hw.start_sweep(test_id, mode, self.plotter.data_queue, self.plotter.abort_event)

        while sweep_thread.is_alive() or not self.plotter.data_queue.empty():
            if not self.plotter.is_running or self.plotter.abort_event.is_set():
                break
            self.plotter.wait(0.01)       # let the GUI run; redraws are paced by the plotter

    def _analyse_and_annotate(self, test_id: int, mode: str) -> None:
        data_xy = self.plotter.get_series_xy(test_id)
        if data_xy is None:
            return
        self._append_result_text(self.analyse(test_id, mode, data_xy), mode)
        self._keep_curve(test_id, finished=True)
        # Re-check label clearance now that this test's labels and result
        # line are on the plot.
        self.plotter.arrange_annotations()

    def annotate(self, ann: plt.Annotation, test_id: int) -> None:
        """Tag a freshly-created annotation with its series and register it."""
        ann.series_id = test_id
        self.plotter.add_annotation(ann)

    # ------------------------------------------------------------------
    # Run logging (results.csv rows and the raw log's curves)
    # ------------------------------------------------------------------

    def log_result(self, mode: str, result) -> None:
        """Append one finished test's results to results.csv.  A logging
        error is printed, never raised, so it can't stop the test or its
        results box."""
        if self._run_id is None:          # the run's raw log gets this name too
            self._run_id = DataLogger.file_name(self.part_number, self.serial_number)
        run = RunInfo(
            run_id=self._run_id, part_number=self.part_number,
            serial_number=self.serial_number, test_stand=self.test_stand,
            simulated=self.hw.replays_sweeps,
        )
        try:
            self._results_log.append(mode, result, run)
        except Exception as exc:          # noqa: BLE001 — see docstring
            print(f"[Program] {mode}: results not logged: {exc}")

    def _keep_curve(self, test_id: int, finished: bool) -> None:
        """Keep *test_id*'s curve for the run's raw log.  Every Start clears
        the plot, so otherwise the log would hold only the last Start's
        tests.  A finished test's curve is replaced only by a later finished
        one; a partial one (stopped part-way) is kept only if the test never
        finished."""
        entry = self.plotter.series_data.get(test_id)
        if test_id not in self.raw_log_columns or not entry or not entry["X"]:
            return
        if finished or test_id not in self._finished_ids:
            self._run_curves[test_id] = {"X": list(entry["X"]), "Y": list(entry["Y"])}
        if finished:
            self._finished_ids.add(test_id)

    def _keep_all_curves(self) -> None:
        for test_id in self.raw_log_columns:
            self._keep_curve(test_id, finished=False)

    # ------------------------------------------------------------------
    # Result text
    # ------------------------------------------------------------------

    def _append_result_text(self, new_text: str, mode: str) -> None:
        if not new_text:
            return
        line = new_text.strip() + "\n"
        # Transient results are shown until the next one, not kept.
        if mode in self.transient_modes:
            self.plotter.part_text.set_text(self._result_text + line)
        else:
            self._result_text += line
            # Test stand is in the window title; P/N and S/N are repeated here
            # so a saved plot image (which has no title bar) still records them.
            display = self._result_text + f"P/N: {self.part_number}, S/N: {self.serial_number or '—'}"
            self.plotter.part_text.set_text(display)
