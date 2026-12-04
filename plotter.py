"""
plotter.py
----------
XYPlotter — a reusable, thread-safe live XY plotting widget built on
matplotlib FuncAnimation.

Design pattern (mirrors LabVIEW QMH + Producer/Consumer):
  • _event_loop thread  → Producer.  Handles discrete UI commands via
    event_queue; performs cyclic data polling on queue.Empty timeout
    (equivalent to a LabVIEW Event Structure Timeout case).
  • update_plot()       → Consumer.  Called by FuncAnimation on the GUI
    thread; drains data_queue and repaints the canvas without blocking.

This class knows nothing about valve modes, pass/fail criteria, or part
numbers.  All test-specific logic lives in TPI (tpi.py).
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.animation import FuncAnimation
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.widgets import Button, TextBox

from config import FLOW_LIMIT, STROKE, SUPPLY_PRESSURE

# ---------------------------------------------------------------------------
# Theme palette & styling helpers
# ---------------------------------------------------------------------------
PANEL       = "#F1F4F7"   # window / figure background (design-system --c-panel)
PLOT_BG     = "#FFFFFF"   # graph background (design-system --c-surface)
INK         = "#0F1620"   # plot border, axis lines, primary text (--c-ink)
GREY        = "#5A6776"   # secondary / disabled text, quadrant labels (--c-ink-3)
GRID        = "#D7DDE3"   # gridlines, reference lines (--c-grid)

GREEN       = "#1C8B53"   # Pressure Gain / PASS (--c-gain)
GREEN_SOFT  = "#E2F1E9"
RED         = "#D2243A"   # Down sweep / live cursor / FAIL (--c-down)
RED_SOFT    = "#FBE6E8"
BLUE        = "#2563C9"   # Up sweep / primary signal (--c-up)
BLUE_SOFT   = "#E5EDF9"
PURPLE      = "#7C42B4"   # Leakage annotation (--c-leak)
PURPLE_SOFT = "#F0E8F7"
PANEL_2     = "#E6EBEF"   # neutral tag background (No Load Drift / default)
AMBER       = "#C9810B"   # warning / out-of-tolerance lamp

_FONT_STACK = ["Tahoma", "MS Sans Serif", "Segoe UI", "Arial", "DejaVu Sans"]


def _apply_theme() -> None:
    """Apply the classic panel palette/typography globally via rcParams."""
    mpl.rcParams.update({
        "font.family":       "sans-serif",
        "font.sans-serif":   _FONT_STACK,
        "figure.facecolor":  PANEL,
        "axes.facecolor":    PLOT_BG,
        "axes.edgecolor":    INK,
        "axes.labelcolor":   INK,
        "axes.titlecolor":   INK,
        "axes.linewidth":    1.0,
        "axes.grid":         False,
        "axes.spines.top":   True,
        "axes.spines.right": True,
        "grid.color":        GRID,
        "grid.linewidth":    0.5,
        "xtick.color":       INK,
        "ytick.color":       INK,
        "text.color":        INK,
    })


_apply_theme()


def style_button(btn: Button, fill: str, text_color: str = INK,
                 bold: bool = True, fontsize: float = 11) -> None:
    """Give a matplotlib Button a flat, rectangular fill (no border)."""
    ax = btn.ax
    ax.patch.set_edgecolor("none")
    ax.patch.set_linewidth(0)
    for spine in ax.spines.values():
        spine.set_visible(False)

    recolor_button(btn, fill, text_color)
    btn.label.set_fontsize(fontsize)
    btn.label.set_fontweight("bold" if bold else "normal")


def recolor_button(btn: Button, fill: str, text_color: str = INK) -> None:
    """Update an already-styled button's fill/label colors, removing hover overlay."""
    btn.ax.patch.set_facecolor(fill)
    btn.color = fill
    btn.hovercolor = fill
    btn.label.set_color(text_color)


def _draw_indicator_card(fig, rect: list[float], label: str, unit: str,
                         value_color: str = INK):
    """
    Create a dedicated Axes styled as an indicator card (caption + big
    colored value + unit). *rect* is its initial [x0, y0, w, h] in
    figure-fraction — pin it to a fixed pixel size/position afterward so it
    survives window resizes like a button.
    Returns (card_ax, value_text).
    """
    card_ax = fig.add_axes(rect)
    card_ax.set_xticks([])
    card_ax.set_yticks([])
    for spine in card_ax.spines.values():
        spine.set_visible(False)

    card_ax.patch.set_facecolor(PLOT_BG)
    card_ax.patch.set_edgecolor(GRID)
    card_ax.patch.set_linewidth(1)

    pad = 0.06
    card_ax.text(pad, 0.74, label.upper(), transform=card_ax.transAxes,
                 fontsize=6.5, color=GREY, fontweight="bold", ha="left", va="center")

    value_text = card_ax.text(pad, 0.32, "--", transform=card_ax.transAxes,
                              fontsize=13, color=value_color, fontweight="bold", ha="left", va="center")

    card_ax.text(1 - pad, 0.32, unit, transform=card_ax.transAxes,
                 fontsize=7.5, color=GREY, ha="right", va="center")

    return card_ax, value_text


def _pin_axes(fig, ax, compute_position) -> None:
    """Register *compute_position(w_px, h_px) -> [x0, y0, w, h]* (figure
    fraction) to reposition *ax* on every resize, and apply it immediately."""
    entries = getattr(fig, "_pinned_axes", None)
    if entries is None:
        entries = fig._pinned_axes = []
        fig.canvas.mpl_connect("resize_event", lambda _evt: _reposition_pinned(fig))

    for i, (existing_ax, _fn) in enumerate(entries):
        if existing_ax is ax:
            entries[i] = (ax, compute_position)
            break
    else:
        entries.append((ax, compute_position))

    _reposition_pinned(fig)


def _pin_axes_top_right(fig, ax, *, width_px: float, height_px: float,
                        right_px: float, top_px: float) -> None:
    """Anchor *ax* to a fixed pixel box measured from the top-right corner of *fig*."""
    def compute_position(w_px, h_px):
        x0 = 1.0 - (right_px + width_px) / w_px
        y0 = 1.0 - (top_px + height_px) / h_px
        return [x0, y0, width_px / w_px, height_px / h_px]

    _pin_axes(fig, ax, compute_position)


def _pin_axes_above_left(fig, ax, ref_ax, *, width_px: float, height_px: float,
                         x_offset_px: float = 0.0, gap_px: float) -> None:
    """Anchor *ax* to a fixed pixel size above *ref_ax*'s top-left corner."""
    def compute_position(w_px, h_px):
        ref_bbox = ref_ax.get_position()
        y0 = ref_bbox.y1 + gap_px / h_px
        x0 = ref_bbox.x0 + x_offset_px / w_px
        return [x0, y0, width_px / w_px, height_px / h_px]

    _pin_axes(fig, ax, compute_position)


def pin_axes_flush(fig, ax, *, width_px: float, height_px: float,
                   right_of: object = None, gap_right_px: float = 0.0,
                   above: object, gap_top_px: float = 0.0) -> None:
    """
    Anchor *ax* to a fixed pixel size, flush against other (fraction-based)
    axes so the alignment holds at any window size.
    """
    def compute_position(w_px, h_px):
        above_bbox = above.get_position()
        if right_of is not None:
            x1 = right_of.get_position().x0 - gap_right_px / w_px
        else:
            x1 = above_bbox.x1
        x0 = x1 - width_px / w_px
        y0 = above_bbox.y1 + gap_top_px / h_px
        return [x0, y0, width_px / w_px, height_px / h_px]

    _pin_axes(fig, ax, compute_position)


def _reposition_pinned(fig) -> None:
    w_px, h_px = fig.get_size_inches() * fig.dpi
    if w_px <= 0 or h_px <= 0:
        return
    for ax, compute_position in fig._pinned_axes:
        # One bad/stale entry must not stop the rest from repositioning, nor
        # raise out of the resize_event callback.
        try:
            ax.set_position(compute_position(w_px, h_px))
        except Exception as exc:
            print(f"[Plotter] pin_axes reposition failed for {ax!r}: {exc}")


def _pin_text(fig, text_artist, compute_xy) -> None:
    """Register *compute_xy(w_px, h_px) -> (x, y)* (figure fraction) to
    reposition *text_artist* on every resize, and apply it immediately."""
    entries = getattr(fig, "_pinned_texts", None)
    if entries is None:
        entries = fig._pinned_texts = []
        fig.canvas.mpl_connect("resize_event", lambda _evt: _reposition_pinned_texts(fig))

    for i, (existing, _fn) in enumerate(entries):
        if existing is text_artist:
            entries[i] = (text_artist, compute_xy)
            break
    else:
        entries.append((text_artist, compute_xy))

    _reposition_pinned_texts(fig)


def _pin_text_above_left(fig, text_artist, ref_ax, *, x_offset_px: float, gap_px: float) -> None:
    """Anchor *text_artist* x_offset_px right of *ref_ax*'s left edge, gap_px above its top edge."""
    def compute_xy(w_px, h_px):
        ref_bbox = ref_ax.get_position()
        y = ref_bbox.y1 + gap_px / h_px
        x = ref_bbox.x0 + x_offset_px / w_px
        return (x, y)

    _pin_text(fig, text_artist, compute_xy)


def _reposition_pinned_texts(fig) -> None:
    w_px, h_px = fig.get_size_inches() * fig.dpi
    if w_px <= 0 or h_px <= 0:
        return
    for text_artist, compute_xy in fig._pinned_texts:
        try:
            text_artist.set_position(compute_xy(w_px, h_px))
        except Exception as exc:
            print(f"[Plotter] pin_text reposition failed for {text_artist!r}: {exc}")


def _style_toolbar(fig) -> None:
    """Recolor the TkAgg navigation toolbar to match the theme."""
    toolbar = getattr(getattr(fig.canvas, "manager", None), "toolbar", None)
    if toolbar is None or not hasattr(toolbar, "winfo_children"):
        return

    def _recolor(widget) -> None:
        for option in ("background", "highlightbackground", "activebackground"):
            try:
                widget.configure({option: PANEL})
            except Exception:
                pass
        try:
            widget.configure(foreground=INK)
        except Exception:
            pass
        for child in widget.winfo_children():
            _recolor(child)

    _recolor(toolbar)


def _add_status_lamp(fig, states: dict[str, str], initial: str):
    """Add a dynamic panel status lamp to the TkAgg navigation toolbar."""
    toolbar = getattr(getattr(fig.canvas, "manager", None), "toolbar", None)
    if toolbar is None or not hasattr(toolbar, "winfo_children"):
        return None, (lambda _name: None)

    import tkinter as tk

    frame = tk.Frame(toolbar, background=PANEL)
    frame.pack(side=tk.RIGHT, padx=(0, 4))

    dot = tk.Label(frame, text="●", background=PANEL, font=("TkDefaultFont", 11))
    dot.grid(row=0, column=0, padx=(0, 3))
    text = tk.Label(frame, font=("TkDefaultFont", 9, "bold"), background=PANEL)
    text.grid(row=0, column=1, sticky="w")

    def set_status(name: str) -> None:
        color = states.get(name, GREY)
        dot.configure(foreground=color)
        text.configure(text=name.upper(), foreground=color)

    set_status(initial)

    frame._next_extra_col = 2
    return frame, set_status


def _add_toolbar_center_frame(fig):
    """Create a Frame on the right side of the TkAgg navigation toolbar."""
    toolbar = getattr(getattr(fig.canvas, "manager", None), "toolbar", None)
    if toolbar is None or not hasattr(toolbar, "winfo_children"):
        return None

    import tkinter as tk

    frame = tk.Frame(toolbar, background=PANEL)
    frame.pack(side=tk.RIGHT, padx=(0, 4))
    frame._next_extra_col = 0
    return frame


def _add_toolbar_label(frame, *, bold: bool = False, color: str = INK):
    """Add a plain text Label to *frame*."""
    import tkinter as tk

    col = getattr(frame, "_next_extra_col", 0)
    frame._next_extra_col = col + 1

    weight = "bold" if bold else "normal"
    label = tk.Label(frame, text="", font=("TkDefaultFont", 9, weight),
                     foreground=color, background=PANEL)
    label.grid(row=0, column=col, padx=(0 if col == 0 else 28, 0), sticky="w")
    return label


def _add_toolbar_combo_readout(fig, color: str = INK):
    """Add a single bold combined Pressure/Flow readout centered in the TkAgg toolbar."""
    toolbar = getattr(getattr(fig.canvas, "manager", None), "toolbar", None)
    if toolbar is None or not hasattr(toolbar, "winfo_children"):
        return None

    import tkinter as tk

    frame = tk.Frame(toolbar, background=PANEL)
    frame.place(relx=0.5, rely=0.5, anchor="center")

    label = tk.Label(frame, text="--", font=("TkDefaultFont", 13, "bold"),
                     foreground=color, background=PANEL)
    label.pack()
    return label

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
# Series IDs routed to the primary (pressure) axis rather than the flow axis.
# Override by passing pressure_series_ids to XYPlotter.__init__().
_DEFAULT_PRESSURE_IDS: frozenset = frozenset({3, 4})

# ---------------------------------------------------------------------------
# Internal type aliases
# ---------------------------------------------------------------------------
SeriesKey = int | str          # raw int for live data; str for overlay artists
DataPoint = Tuple[SeriesKey, float, float, float, float]   # id, x, y, flow, pressure


class _TkLabelText:
    """Adapts a Tk Label to the same `.set_text(...)` interface as a
    matplotlib Text, so callers don't need to care which one they have."""

    def __init__(self, label) -> None:
        self._label = label

    def set_text(self, s: str) -> None:
        self._label.configure(text=s)


class _SafeTextBox(TextBox):
    """Work around matplotlib 3.10 decorating TextBox._resize with
    @_call_with_reparented_event, which accesses event.inaxes on ResizeEvent."""

    def _resize(self, _event) -> None:
        self.stop_typing()


class XYPlotter:
    """Live XY plotter with a QMH-style background event/poll loop."""

    # ------------------------------------------------------------------
    # Construction / layout
    # ------------------------------------------------------------------

    def __init__(
        self,
        update_interval: int = 10,
        pressure_series_ids: frozenset = _DEFAULT_PRESSURE_IDS,
    ) -> None:
        """
        Args:
            update_interval:     FuncAnimation frame interval in milliseconds.
                                 Use ~10 ms for fast sweeps, ~50 ms for slow ones.
            pressure_series_ids: Series IDs that belong on the primary pressure
                                 axis.  All other integer IDs go to flow_ax.
        """
        self._interval = update_interval
        self._pressure_ids = pressure_series_ids

        self._build_figure()
        self._build_layout()
        self._init_state()
        self._start_background_thread()
        self._start_animation()

    def _build_figure(self) -> None:
        self.fig: Figure
        self.ax:  Axes
        self.fig, self.ax = plt.subplots(figsize=(10, 5), dpi=100)

        plt.subplots_adjust(top=0.9, bottom=0.1, left=0.1, right=0.92)
        self.ax.grid(False)

        _style_toolbar(self.fig)
        self._lamps_frame, self._set_daq_status = _add_status_lamp(
            self.fig,
            {
                "Acquiring":  BLUE,
                "DAQ Ready":  GREEN,
                "Out of Tol": AMBER,
                "Standby":    GREY,
            },
            initial="Standby",
        )
        self._toolbar_center_frame = _add_toolbar_center_frame(self.fig)

        # Connect canvas events
        self.fig.canvas.mpl_connect("close_event", self._on_close)
        self.fig.canvas.mpl_connect("key_press_event", self._on_key)

    def _build_layout(self) -> None:
        """Axes labels, ticks, secondary axis, reference lines, buttons."""
        if self.fig.canvas.manager is not None:
            self.fig.canvas.manager.set_window_title("FlowGrind - XY Plotter")

        # Primary axis  (pressure / position)
        self.ax.set_xlabel("Spool Position (in)")
        self.ax.set_xlim(-STROKE, STROKE)
        self.ax.set_xticks(np.arange(-STROKE, STROKE, STROKE / 4))
        self.ax.set_ylabel("Pressure (psi)")
        self.ax.set_ylim(-SUPPLY_PRESSURE, SUPPLY_PRESSURE)
        self.ax.set_yticks(np.arange(-SUPPLY_PRESSURE, SUPPLY_PRESSURE, SUPPLY_PRESSURE / 3))

        # Secondary axis  (flow)
        self.flow_ax: Axes = self.ax.twinx()
        self.flow_ax.set_ylabel("Flow (gpm)")
        self.flow_ax.set_ylim(-FLOW_LIMIT, FLOW_LIMIT)
        self.flow_ax.set_yticks(np.linspace(-FLOW_LIMIT, FLOW_LIMIT, 5))
        self.flow_ax.grid(False)

        # Disable the toolbar's "x=... y=..." cursor coordinate readout —
        # the indicator cards/live value line cover that need.
        self.ax.format_coord = lambda x, y: ""
        self.flow_ax.format_coord = lambda x, y: ""

        # Quadrant labels
        for label, (x, y) in {"D": (0.95, 0.9), "B": (0.05, 0.9),
                               "A": (0.95, 0.1), "C": (0.05, 0.1)}.items():
            self.ax.annotate(label, xy=(x, y), xycoords="axes fraction",
                             fontsize=14, fontweight="bold", color=GREY,
                             ha="center", va="center")

        # Horizontal reference lines on flow axis
        for frac in (0.1, 0.3):
            self.flow_ax.axhline(y= FLOW_LIMIT * frac, color=GRID, linestyle="--", linewidth=1)
            self.flow_ax.axhline(y=-FLOW_LIMIT * frac, color=GRID, linestyle="--", linewidth=1)

        # Info text box (pinned to the upper-right corner of the axes)
        self.part_text = self.ax.text(
            0.98, 0.95, "",
            transform=self.ax.transAxes,
            fontsize=10, family="monospace",
            verticalalignment="top", horizontalalignment="right",
            multialignment="left", color=INK,
            bbox=dict(boxstyle="square,pad=0.5",
                      facecolor=PLOT_BG, edgecolor="none", linewidth=0),
        )

        # Timing diagnostic — centered in the toolbar, independent of the
        # status lamp (which sits on the toolbar's right), when available
        # (real Tk window); otherwise (no toolbar) fall back to figure-level text.
        if self._toolbar_center_frame is not None:
            self.timing_text = _TkLabelText(
                _add_toolbar_label(self._toolbar_center_frame, color=GREY)
            )
            self.timing_text.set_text("Plot Loop: -- ms")
        else:
            self.timing_text = self.fig.text(
                0.998, 0.03, "Plot Loop: -- ms",
                fontsize=8, family="monospace",
                verticalalignment="bottom", horizontalalignment="right", color=GREY,
            )

        # Part/serial identification — centered at the top of the graph.
        # P/N is an editable TextBox (operator can correct it without
        # restarting); S/N stays plain text (set via preUUT()'s prompt).
        self.on_part_number_change: Optional[Callable[[str], None]] = None
        self.sn_text = self.fig.text(
            0.48, 0.95, "",
            fontsize=8, family="monospace", fontweight="bold",
            verticalalignment="center", horizontalalignment="left", color=INK,
        )
        _pin_text_above_left(self.fig, self.sn_text, self.ax, x_offset_px=410, gap_px=25)
        ax_pn = self.fig.add_axes([0.36, 0.916, 0.14, 0.068])
        self.pn_textbox = _SafeTextBox(ax_pn, "P/N: ", initial="")
        self.pn_textbox.label.set_fontsize(8)
        self.pn_textbox.label.set_color(GREY)
        self.pn_textbox.text_disp.set_fontsize(8)
        self.pn_textbox.text_disp.set_fontweight("bold")
        ax_pn.patch.set_edgecolor("none")
        ax_pn.patch.set_linewidth(0)
        for spine in ax_pn.spines.values():
            spine.set_visible(False)
        self.pn_textbox.on_submit(self._on_pn_submit)
        _pin_axes_above_left(
            self.fig, ax_pn, self.ax, width_px=140, height_px=34, x_offset_px=260, gap_px=8,
        )

        # Live indicators — Spool/Pressure/Flow. Pressure+Flow combine into a
        # single "2,987 psi · 0.03 gpm" readout packed into the toolbar
        # (left side, next to the default Home/Pan/Zoom/Save buttons) when
        # available (real Tk window); Spool Pos. stays as a fixed-pixel-size
        # card pinned above the graph. No-toolbar backends fall back to
        # separate cards for all three.
        specs = (
            ("spool",    "Spool Pos.", "in",  INK),
            ("pressure", "Pressure",   "psi", RED),
            ("flow",     "Flow",       "gpm", BLUE),
        )
        self._indicator_values: Dict[str, object] = {}
        card_specs = specs
        if self._lamps_frame is not None:
            self._pressure_flow_text = _TkLabelText(
                _add_toolbar_combo_readout(self.fig, color=INK)
            )
            card_specs = specs[:1]
        else:
            self._pressure_flow_text = None

        if card_specs:
            # Anchored above self.ax (gap_px above its top edge) rather than
            # a fixed pixel offset from the figure's top edge — so the row
            # keeps a constant gap above the graph instead of drifting down
            # into it once the window gets short enough that the (fraction-
            # based) axes top edge rises above a fixed-from-figure-top pin.
            card_w_px, card_h_px, card_gap_px = 160, 34, 10
            for i, (key, label, unit, color) in enumerate(card_specs):
                card_ax, value_text = _draw_indicator_card(
                    self.fig, [0.1, 0.9, 0.1, 0.05], label, unit, color
                )
                _pin_axes_above_left(
                    self.fig, card_ax, self.ax, width_px=card_w_px, height_px=card_h_px,
                    x_offset_px=i * (card_w_px + card_gap_px), gap_px=8,
                )
                self._indicator_values[key] = value_text

            # "Zero" button — resets the Spool Pos. readout to 0.000, right
            # next to its card (skipped when the no-toolbar fallback shows all
            # three cards side by side).
            if len(card_specs) == 1:
                ax_zero = self.fig.add_axes([0.1, 0.9, 0.05, 0.05])
                self.btn_zero_spool = Button(ax_zero, "Zero")
                self.btn_zero_spool.on_clicked(self._zero_spool_pos)
                style_button(self.btn_zero_spool, fill=PANEL_2, text_color=INK,
                             bold=False, fontsize=8)
                _pin_axes_above_left(
                    self.fig, ax_zero, self.ax, width_px=50, height_px=card_h_px,
                    x_offset_px=card_w_px + card_gap_px, gap_px=8,
                )

        # Start/Stop button
        ax_run = self.fig.add_axes([0.80, 0.93, 0.12, 0.05])
        self.btn_run = Button(ax_run, "Start")
        self.btn_run.on_clicked(self._toggle_run)
        style_button(self.btn_run, fill=GREEN, text_color="#FFFFFF", bold=False, fontsize=9)
        _pin_axes_top_right(self.fig, ax_run, width_px=90, height_px=26, right_px=20, top_px=15)

    def _init_state(self) -> None:
        """Initialise all mutable state containers."""
        # series_data: persistent store for every plotted series
        self.series_data: Dict[SeriesKey, Dict[str, list]] = {}
        # lines: matplotlib Line2D objects keyed by series_id
        self.lines: Dict[SeriesKey, plt.Line2D] = {}
        # dynamic_annotations: post-sweep artist list (cleared on reset)
        self.dynamic_annotations: List[plt.Annotation] = []

        self.is_running: bool = False
        self._last_frame_time: float = time.time()

        # Optional callable () -> (x, flow, pressure), polled every animation
        # frame while idle (no sweep running) so the indicators show live
        # sensor values even between tests, not just "--". Set by the host
        # (e.g. TPI.hw.read_all_channels) — left None disables idle polling.
        self.idle_reader: Optional[Callable[[], Tuple[float, float, float]]] = None

        # Optional callable () -> bool reporting whether the DAQ channels
        # are connected/healthy. Drives the panel lamp's "DAQ Ready" vs.
        # "Out of Tol" state while idle. Set by the host (e.g. TPI).
        self.is_channels_ready: Optional[Callable[[], bool]] = None

        self._base_window_title: str = "FlowGrind - XY Plotter"
        self._last_timestamp: str = ""

        # Thread-safe queues
        self.data_queue:  queue.Queue[DataPoint] = queue.Queue()
        self.event_queue: queue.Queue[dict]      = queue.Queue()

        # Live tracking dots for the active sweep
        self.live_point_ax, = self.ax.plot([], [], marker="o", color=RED, markersize=5, zorder=10)
        self.live_point_flow, = self.flow_ax.plot([], [], marker="o", color=RED, markersize=5, zorder=10)

        # Thread lifecycle
        self._stop_event = threading.Event()
        self.abort_event = threading.Event()

    @property
    def pressure_ids(self) -> frozenset:
        """Series IDs routed to the pressure axis rather than the flow axis."""
        return self._pressure_ids

    @property
    def stop_event(self) -> threading.Event:
        """Public handle so callers can check/wait without touching internals."""
        return self._stop_event

    # ------------------------------------------------------------------
    # Background thread (Producer / QMH event loop)
    # ------------------------------------------------------------------

    def _start_background_thread(self) -> None:
        self._event_thread = threading.Thread(
            target=self._event_loop, daemon=True
        )
        self._event_thread.start()

    def _event_loop(self) -> None:
        """
        LabVIEW-style QMH event loop.

        • Blocking get(timeout=...) handles discrete commands immediately.
        • queue.Empty branch == Timeout case: perform cyclic simulation poll.
        """
        while not self._stop_event.is_set():
            try:
                cmd_dict = self.event_queue.get(timeout=self._interval / 1000.0)
                self._handle_command(cmd_dict)
            except queue.Empty:
                pass

    def _handle_command(self, cmd_dict: dict) -> None:
        cmd = cmd_dict.get("cmd", "")
        if cmd == "START":
            with self.data_queue.mutex:
                self.data_queue.queue.clear()
        elif cmd == "EXIT":
            self._stop_event.set()

    # ------------------------------------------------------------------
    # FuncAnimation consumer
    # ------------------------------------------------------------------

    def _start_animation(self) -> None:
        self.anim = FuncAnimation(
            self.fig,
            self._update_plot,
            interval=self._interval,
            blit=False,
            cache_frame_data=False,
        )

    def _update_plot(self, _frame) -> None:
        """Drain data_queue, update line data, refresh timing display."""
        try:
            self._update_plot_impl()
        except Exception as exc:
            # FuncAnimation stops calling this callback forever if it ever
            # raises — that silently halts all plotting with no error shown
            # to the operator. Log and keep going instead.
            print(f"[Plotter] _update_plot frame failed, skipping: {exc}")

    def _update_plot_impl(self) -> None:
        now = time.time()
        loop_ms = (now - self._last_frame_time) * 1000
        self._last_frame_time = now
        self.timing_text.set_text(f"Plot Loop: {loop_ms:.1f} ms")

        current_timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        if current_timestamp != self._last_timestamp:
            self._last_timestamp = current_timestamp
            if self.fig.canvas.manager is not None:
                self.fig.canvas.manager.set_window_title(f"{self._base_window_title} | {current_timestamp}")

        has_new = False
        last_x, last_y = None, None
        last_flow, last_pressure = None, None
        last_sid = None
        while True:
            try:
                series_id, x, y, flow, pressure = self.data_queue.get_nowait()
                self._ensure_series(series_id)
                self.series_data[series_id]["X"].append(x)
                self.series_data[series_id]["Y"].append(y)
                has_new = True
                last_x, last_y = x, y
                last_flow, last_pressure = flow, pressure
                last_sid = series_id
            except queue.Empty:
                break

        if has_new:
            for sid, line in self.lines.items():
                d = self.series_data[sid]
                line.set_data(d["X"], d["Y"])

            if last_x is not None and last_y is not None and last_sid is not None:
                if last_sid in self._pressure_ids:
                    self.live_point_ax.set_data([last_x], [last_y])
                    self.live_point_flow.set_data([], [])
                else:
                    self.live_point_flow.set_data([last_x], [last_y])
                    self.live_point_ax.set_data([], [])

                self._indicator_values["spool"].set_text(f"{last_x:.3f}")
                if self._pressure_flow_text is not None:
                    if last_sid in self._pressure_ids:
                        self._pressure_flow_text.set_text(f"{last_y:,.1f} psi")
                    else:
                        self._pressure_flow_text.set_text(f"{last_y:,.2f} gpm")
                else:
                    self._indicator_values["pressure"].set_text(f"{last_pressure:.1f}")
                    self._indicator_values["flow"].set_text(f"{last_flow:.3f}")

        elif not self.is_running and callable(self.idle_reader):
            # No sweep running — poll the DAQ directly so the indicators read
            # live sensor values between tests instead of sitting at "--".
            # Gated on is_running to avoid two threads reading the same
            # nidaqmx Task at once (the sweep thread also calls this).
            # Any hardware read error here must NOT propagate — an exception
            # raised inside this FuncAnimation callback silently stops all
            # future redraws, which looks exactly like "the plot stopped
            # updating" even though the rest of the app is still running.
            try:
                x, flow, pressure = self.idle_reader()
            except Exception as exc:
                print(f"[Plotter] idle_reader failed, skipping this frame: {exc}")
            else:
                self._indicator_values["spool"].set_text(f"{x:.3f}")
                if self._pressure_flow_text is not None:
                    self._pressure_flow_text.set_text(f"{pressure:,.1f} psi · {flow:.2f} gpm")
                else:
                    self._indicator_values["pressure"].set_text(f"{pressure:.1f}")
                    self._indicator_values["flow"].set_text(f"{flow:.3f}")

            if callable(self.is_channels_ready):
                ready = False
                try:
                    ready = self.is_channels_ready()
                except Exception as exc:
                    print(f"[Plotter] is_channels_ready failed: {exc}")
                self.set_daq_status("DAQ Ready" if ready else "Out of Tol")

        # FuncAnimation runs with blit=False, so the full canvas is redrawn
        # each frame and this callback's return value is never consulted —
        # no need to build/return an artist list.

    def _ensure_series(self, series_id: SeriesKey) -> None:
        """Create series_data entry and a blank Line2D on first encounter."""
        if series_id in self.series_data:
            return
        self.series_data[series_id] = {"X": [], "Y": []}
        color = GREY
        ax = self.ax if series_id in self._pressure_ids else self.flow_ax
        line, = ax.plot(
            [], [], marker="s", markersize=3, color=color,
            linewidth=0, markerfacecolor="white", markeredgecolor=color,
        )
        self.lines[series_id] = line

    # ------------------------------------------------------------------
    # Public control API
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start (or resume) data acquisition."""
        self.is_running = True
        self.abort_event.clear()
        self.btn_run.label.set_text("Stop")
        recolor_button(self.btn_run, fill=RED, text_color="#FFFFFF")
        self.set_daq_status("Acquiring")
        self.event_queue.put({"cmd": "START"})

    def stop(self) -> None:
        """Pause data acquisition without resetting state."""
        self.is_running = False
        self.abort_event.set()
        self.btn_run.label.set_text("Start")
        recolor_button(self.btn_run, fill=GREEN, text_color="#FFFFFF")
        self._reset_live_readouts()
        self.event_queue.put({"cmd": "STOP"})

    def _reset_live_readouts(self) -> None:
        """Clear the live-point markers and the Spool/Pressure/Flow cards."""
        self.live_point_ax.set_data([], [])
        self.live_point_flow.set_data([], [])
        for value_text in self._indicator_values.values():
            value_text.set_text("--")
        if self._pressure_flow_text is not None:
            self._pressure_flow_text.set_text("--")

    def _set_btn_run_state(self, *, active: bool) -> None:
        """Configure the Run button's active state and matching label colour."""
        self.btn_run.label.set_text("Start")
        self.btn_run.set_active(active)
        if active:
            recolor_button(self.btn_run, fill=GREEN, text_color="#FFFFFF")
        else:
            recolor_button(self.btn_run, fill=PANEL, text_color=GREY)
        self.fig.canvas.draw_idle()

    def set_idle(self) -> None:
        """Disable the run button after a test completes."""
        self.is_running = False
        self._set_btn_run_state(active=False)
        self._reset_live_readouts()

    def set_ready(self) -> None:
        """Re-enable the run button (e.g. after loading new data)."""
        self.is_running = False
        self._set_btn_run_state(active=True)
        self._reset_live_readouts()

    def clear(self, _event=None) -> None:
        """Reset all plotted data, annotations, and result text."""
        self.set_ready()

        for k in self.series_data:
            self.series_data[k] = {"X": [], "Y": []}
            if k in self.lines:
                self.lines[k].set_data([], [])

        for ann in self.dynamic_annotations:
            try:
                ann.remove()
            except ValueError:
                pass
        self.dynamic_annotations.clear()

        with self.data_queue.mutex:
            self.data_queue.queue.clear()

        # Preserve only header lines (up to and including "Supply Press:")
        text = self.part_text.get_text()
        header_lines = []
        for line in text.split("\n"):
            header_lines.append(line)
            if "Supply Press:" in line:
                break
        self.part_text.set_text("\n".join(header_lines) + "\n")
        self._reset_live_readouts()
        self.fig.canvas.draw_idle()

    def get_series_xy(self, series_id: SeriesKey) -> Optional[np.ndarray]:
        """
        Return a clean (N, 2) float array for *series_id*, or None.

        Rows containing NaN are removed.  Returns None when no data exists
        or all rows are invalid.
        """
        entry = self.series_data.get(series_id)
        if not entry or not entry["X"]:
            return None
        arr = np.column_stack((entry["X"], entry["Y"]))
        arr = arr[~np.isnan(arr).any(axis=1)]
        return arr if len(arr) > 0 else None

    def add_overlay_series(
        self,
        key: str,
        x: list,
        y: list,
        artist: plt.Artist,
    ) -> None:
        """Register an overlay line (fit, mask, intercept) so it is tracked."""
        self.series_data[key] = {"X": x, "Y": y}
        self.lines[key] = artist

    def add_annotation(self, ann: plt.Annotation) -> None:
        """Register a dynamic annotation for lifecycle management."""
        self.dynamic_annotations.append(ann)

    def set_window_title(self, title: str) -> None:
        self._base_window_title = title
        self._last_timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        if self.fig.canvas.manager is not None:
            self.fig.canvas.manager.set_window_title(f"{self._base_window_title} | {self._last_timestamp}")

    def set_part_info(self, part_number: str, serial_number: str) -> None:
        """Show the part/serial number at the top of the graph."""
        if self.pn_textbox.text != part_number:
            self.pn_textbox.set_val(part_number)
        self.sn_text.set_text(f"S/N: {serial_number or '—'}")

    def _on_pn_submit(self, text: str) -> None:
        """Notify the host (e.g. TPI) when the operator edits P/N and presses Enter."""
        if callable(self.on_part_number_change):
            self.on_part_number_change(text.strip())

    def set_daq_status(self, status: str) -> None:
        """Switch the toolbar's panel lamp to one of "Acquiring", "DAQ Ready",
        "Out of Tol", or "Standby". No-op when there's no Tk toolbar."""
        self._set_daq_status(status)

    # ------------------------------------------------------------------
    # Internal event handlers
    # ------------------------------------------------------------------

    def _toggle_run(self, _event) -> None:
        if self.is_running:
            self.stop()
        else:
            self.start()

    def _zero_spool_pos(self, _event) -> None:
        """Reset the Spool Pos. readout to 0.000 (display only)."""
        self._indicator_values["spool"].set_text("0.000")

    def _on_close(self, _event) -> None:
        self._stop_event.set()
        self.abort_event.set()
        self.event_queue.put({"cmd": "EXIT"})
        self.is_running = False
        if getattr(self.anim, "event_source", None) is not None:
            self.anim.event_source.stop()

    def _on_key(self, event) -> None:
        key = str(getattr(event, "key", "") or "").lower()
        if key == "f8":
            self._toggle_run(event)
        elif key == "f4":
            try:
                plt.close(self.fig)
            except Exception:
                pass
