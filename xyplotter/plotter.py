"""
xyplotter/plotter.py
--------------------
XYPlotter — the parent class of every XY-plotter application.

Responsibilities:
  • Own the test sequence and the selector (which tests each Start runs).
  • Drive PlotWindow: acquire each test's sweep from the hardware, then hand
    the curve to the application's analyse() hook.
  • Keep the run's results text, log each test's results (ResultsLog) and
    the run's raw curves (DataLogger).
  • Follow the LabVIEW/TestStand lifecycle: startup → preUUT → execute (per
    test) → postUUT → release.

An application subclasses XYPlotter and implements analyse() (analysis and
annotations for one finished test), and optionally prepare_display() and
pane_pages().  XYPlotter uses only PlotWindow's public API.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.widgets import Button

from .config import TestStep
from .datalog import DataLogger, ResultsLog, RowsFor, RunInfo
from .dock_pane import DockPane, Page
from .window import (
    BLUE,
    GREY,
    INK,
    PANEL,
    PLOT_BG,
    PlotSpec,
    PlotWindow,
    pin_axes_flush,
    recolor_button,
    style_button,
)


class Hardware(Protocol):
    """What XYPlotter needs from an application's test-stand hardware."""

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

class Dropdown:
    """A button that opens a list of options under it, rendered as a colored
    tag chip (dot + colored label) matching the design-system TestTag.jsx look."""

    def __init__(self, ax: plt.Axes, options: Sequence[str],
                 styles: Mapping[str, Tuple[str, str]],
                 on_pick: Callable[[str], None], is_enabled: Callable[[], bool]):
        self.options = tuple(options)
        self.styles = dict(styles)            # name -> (ink color, soft tint background)
        self.val = self.options[0]
        self._on_pick = on_pick
        self._is_enabled = is_enabled
        self.btn = Button(ax, self.val)
        self.btn.on_clicked(self._open)
        style_button(self.btn, fill=PANEL, text_color=INK)

        self.btn.label.set_ha("left")
        self.btn.label.set_position((0.18, 0.5))
        self.dot, = ax.plot([0.08], [0.5], marker="o", markersize=7,
                             transform=ax.transAxes, clip_on=False)
        ax.plot([0.92], [0.5], marker="v", markersize=5, color=GREY, transform=ax.transAxes)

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

    def select(self, name: str) -> None:
        """Select option *name*, as if picked from the list."""
        self.val = name
        self.restore()
        self._on_pick(name)

    def _open(self, _event) -> None:
        if self._is_enabled():
            name = _pick_from_menu(self.btn.ax, self.options)
            if name is not None:
                self.select(name)


def _pick_from_menu(ax: plt.Axes, labels: Sequence[str]) -> Optional[str]:
    """Show a menu of *labels* under the button *ax* and wait for a pick;
    None if it is dismissed."""
    fig = ax.figure
    canvas = fig.canvas
    window = getattr(canvas.manager, "window", None)
    if window is None:
        return None
    # The button's bottom-left corner and width, in canvas pixels from the top-left.
    bbox = ax.get_window_extent()
    x_px, y_px = bbox.x0, fig.bbox.height - bbox.y0

    if hasattr(window, "winfo_toplevel"):
        import tkinter as tk

        widget = canvas.get_tk_widget()
        picked: List[str] = []
        menu = tk.Menu(widget, tearoff=0)
        for label in labels:
            menu.add_command(label=label, command=lambda label=label: picked.append(label))
        try:
            menu.tk_popup(widget.winfo_rootx() + int(x_px), widget.winfo_rooty() + int(y_px))
        finally:
            menu.grab_release()
        widget.update()                 # let the pick land before reading it
        return picked[0] if picked else None

    from matplotlib.backends.qt_compat import QtCore, QtWidgets

    ratio = getattr(canvas, "device_pixel_ratio", 1) or 1
    menu = QtWidgets.QMenu(canvas)
    menu.setMinimumWidth(int(bbox.width / ratio))
    # The graph's light colors, also when Windows uses a dark theme.
    menu.setStyleSheet(f"QMenu {{ background: {PLOT_BG}; color: {INK}; border: 1px solid {GREY}; }} "
                       f"QMenu::item {{ padding: 5px 16px; }} "
                       f"QMenu::item:selected {{ background: {BLUE}; color: {PLOT_BG}; }}")
    for label in labels:
        menu.addAction(label)
    action = menu.exec(canvas.mapToGlobal(QtCore.QPoint(int(x_px / ratio), int(y_px / ratio))))
    menu.deleteLater()
    return action.text() if action is not None else None


# ---------------------------------------------------------------------------
# XYPlotter
# ---------------------------------------------------------------------------

class XYPlotter:
    """Parent class of an XY-plotter application: subclass it and implement
    analyse().  Its live plot is a PlotWindow, ``self.window``."""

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
            selections:      the selector's options, in list order.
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
            raise ValueError("XYPlotter needs at least one selector option")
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
        self._test_selector: Optional[Dropdown] = None

        # Running text for the info box; accumulates across a Start's tests.
        self._result_text: str = ""

        # A run is this session (one S/N): its results go to results.csv as
        # each test finishes, and its curves to one raw log at the end, both
        # under _run_id (the raw log's file name, fixed by the first result).
        self._results_log = ResultsLog(os.path.join(log_dir, results_file), rows_for)
        self._run_id: Optional[str] = None
        self._run_curves: Dict[int, Dict[str, list]] = {}   # test_id -> curve for the raw log
        self._finished_ids: set = set()                     # test_ids analysed this run

        self.window = self._make_window(update_interval)
        # Tag each reading on the indicator cards with its test.
        self.window.series_labels = {tid: step.label for tid, step in self.tests.items()}
        # Between sweeps the indicators show live readings when the hardware
        # is connected; otherwise they hold the last sweep values.
        self.window.idle_reader = self.hw.read_idle
        # Status lamp: ready when connected, offline otherwise, acquiring
        # while a sweep runs — each with the hardware detail.
        self.window.is_channels_ready = lambda: self.hw.is_connected
        self.window.hardware_detail = self.hw.status_detail

        # The dock pane, folded until its arrow button is clicked.
        pages = self.pane_pages()
        self._pane = DockPane(self.window.fig, pages, guide_ax=self.window.ax)
        self.window.btn_pane.ax.set_visible(bool(pages))
        if pages:
            self.window.on_toggle_pane = self._toggle_pane
        self.selection_changed(self._selection())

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

    def track_sweep(self, test_id: int, done: bool) -> None:
        """Follow a running sweep (optional).  Called on the GUI thread many
        times a second while the sweep runs, so return quickly, and once
        with *done* when it has ended or was stopped."""

    def selection_changed(self, selection: Selection) -> None:
        """The operator picked *selection* in the selector; also called once
        at the start (optional)."""

    def pane_pages(self) -> List[Page]:
        """The dock pane's pages, one tab each; none by default (no pane)."""
        return []

    # ------------------------------------------------------------------
    # Window setup and events
    # ------------------------------------------------------------------

    def _window_title(self, title: str) -> str:
        return f"{title} | Test Stand: {self.test_stand}"

    def _make_window(self, update_interval: int) -> PlotWindow:
        p = PlotWindow(self.spec, update_interval=update_interval)
        p.set_window_title(self._window_title(self.spec.title))
        p.set_part_info(self.part_number, self.serial_number)
        p.part_text.set_text(self._result_text)

        p.btn_run.on_clicked(self._on_restart)
        p.fig.canvas.mpl_connect("close_event", self._on_window_close)
        p.fig.canvas.mpl_connect("key_press_event", self._on_key)

        # Align Start with the graph outline — right edge flush with the
        # axes' right spine, bottom edge a fixed gap above its top spine —
        # recomputed on every resize, so the alignment holds at any window
        # size.  Same height as the indicator row so it reads as one strip.
        pin_axes_flush(p.fig, p.btn_run.ax, width_px=90, height_px=34,
                       above=p.ax, gap_top_px=8)

        ax_selector = p.fig.add_axes([0.60, 0.86, 0.18, 0.05])
        pin_axes_flush(p.fig, ax_selector, width_px=180, height_px=34,
                       right_of=p.btn_run.ax, gap_right_px=8,
                       above=p.ax, gap_top_px=8)

        self._test_selector = Dropdown(
            ax_selector,
            [s.name for s in self.selections],
            {s.name: (s.ink, s.soft) for s in self.selections},
            on_pick=lambda _name: self.selection_changed(self._selection()),
            is_enabled=lambda: not self._is_executing,
        )
        return p

    def _toggle_pane(self) -> None:
        """Arrow button: unfold or fold the dock pane, also while a test runs."""
        self._pane.toggle()
        self.window.set_pane_open(self._pane.is_open)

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
        if not self.window.is_running or self._is_executing:
            return

        selection = self._selection()
        self._keep_all_curves()           # Start clears the plot
        self.window.clear()
        self._result_text = ""
        self.reset_run_display()
        self.window.part_text.set_text("")

        if not self.window.is_running:
            self.window.start()

        # During a show_steps selection the selector shows the test being
        # run, then goes back to the selection (finished or stopped).
        show_each = selection.show_steps and self._test_selector is not None
        try:
            for tid in selection.test_ids:
                if not self.window.is_running or self.window.abort_event.is_set():
                    break
                name = self._step_name(tid) if show_each else None
                if name:
                    self._test_selector.show(name)
                self.execute(tid)
        finally:
            if show_each:
                self._test_selector.restore()

        if self.window.is_running:
            self.window.set_ready()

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
        self.window.set_part_info(self.part_number, self.serial_number)

    def execute(self, test_id: int) -> None:
        """
        Run a single test identified by *test_id*: acquire its sweep, then
        analyse it and render the results on the plot.
        """
        step = self.tests.get(test_id)
        if step is None:
            return

        self._is_executing = True
        try:
            self.window.set_window_title(self._window_title(step.title))
            self.prepare_display(test_id, step.mode)
            self._acquire(test_id, step.mode)
            if self.window.is_running:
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
        self.window.start()
        sweep_thread = self.hw.start_sweep(test_id, mode, self.window.data_queue, self.window.abort_event)

        tracking = True
        while sweep_thread.is_alive() or not self.window.data_queue.empty():
            if not self.window.is_running or self.window.abort_event.is_set():
                break
            tracking = tracking and self._track(test_id, done=False)
            self.window.wait(0.01)       # let the GUI run; redraws are paced by the window
        if tracking and self.window.is_running:
            self._track(test_id, done=True)

    def _track(self, test_id: int, done: bool) -> bool:
        """Call track_sweep.  An error is printed, never raised, so it can't
        stop the test; False then, to stop tracking this sweep."""
        try:
            self.track_sweep(test_id, done)
            return True
        except Exception as exc:          # noqa: BLE001 — see docstring
            print(f"[Program] sweep tracking stopped: {exc}")
            return False

    def _analyse_and_annotate(self, test_id: int, mode: str) -> None:
        data_xy = self.window.get_series_xy(test_id)
        if data_xy is None:
            return
        self._append_result_text(self.analyse(test_id, mode, data_xy), mode)
        self._keep_curve(test_id, finished=True)
        # Re-check label clearance now that this test's labels and result
        # line are on the plot.
        self.window.arrange_annotations()

    def annotate(self, ann: plt.Annotation, test_id: int) -> None:
        """Tag a freshly-created annotation with its series and register it."""
        ann.series_id = test_id
        self.window.add_annotation(ann)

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
        entry = self.window.series_data.get(test_id)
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
            self.window.part_text.set_text(self._result_text + line)
        else:
            self._result_text += line
            # Test stand is in the window title; P/N and S/N are repeated here
            # so a saved plot image (which has no title bar) still records them.
            display = self._result_text + f"P/N: {self.part_number}, S/N: {self.serial_number or '—'}"
            self.window.part_text.set_text(display)
