"""
xyplotter/window.py
-------------------
PlotWindow — a live XY plotting window for test stands, thread-safe and
built on a matplotlib GUI timer.  One X axis and two Y axes: the left
(primary) axis and the right one (a twin).  What the axes and readout cards
show, their ranges and guides come from a PlotSpec the application passes.

Threading model (mirrors a LabVIEW QMH + Producer/Consumer):
  • Producer  — any thread (e.g. an application's sweep thread) pushes
    (series_id, x, y, left, right) tuples onto ``data_queue``: x and y are
    the plotted point, left and right the readings for the left- and
    right-axis readout cards (NaN: not measured).
  • Consumer  — ``_update_plot`` runs on the GUI thread on every timer
    tick: it drains ``data_queue``, updates the series and live readouts,
    polls ``idle_reader`` while no sweep is running, and redraws the canvas
    only when something changed (see _redraw_if_needed).
  • Command loop — a daemon thread services ``event_queue`` like a QMH
    message handler ("START" drops stale samples, "EXIT" ends the loop).

This module knows nothing about test modes, pass/fail criteria, or part
numbers.  All test-specific logic lives in the application (see
xyplotter.plotter.XYPlotter).

Module layout:
  1. Theme palette and global rcParams
  2. Widget styling (buttons, indicator cards)
  3. Pixel-pinned layout (widgets keep a fixed pixel size across resizes)
  4. Toolbar add-ons (status lamp, plot-loop timing)
  5. PlotSpec / AxisSpec (what the application wants shown)
  6. PlotWindow
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, NamedTuple, Optional, Protocol, Sequence, Tuple

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.text import Text
from matplotlib.ticker import FixedLocator
from matplotlib.transforms import Bbox
from matplotlib.widgets import Button

# ===========================================================================
# 1. Theme palette
# ===========================================================================
PANEL       = "#F1F4F7"   # window / figure background (design-system --c-panel)
PLOT_BG     = "#FFFFFF"   # graph background (design-system --c-surface)
INK         = "#0F1620"   # plot border, axis lines, primary text (--c-ink)
GREY        = "#5A6776"   # secondary / disabled text, quadrant labels (--c-ink-3)
GRID        = "#D7DDE3"   # gridlines, reference lines (--c-grid)
WHITE       = "#FFFFFF"   # text on filled (green/red) buttons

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


# ===========================================================================
# 2. Widget styling
# ===========================================================================
def _hide_frame(ax: Axes) -> None:
    """Remove an Axes' border: no patch edge and no spines."""
    ax.patch.set_edgecolor("none")
    ax.patch.set_linewidth(0)
    for spine in ax.spines.values():
        spine.set_visible(False)


def style_button(btn: Button, fill: str, text_color: str = INK,
                 bold: bool = True, fontsize: float = 11) -> None:
    """Give a matplotlib Button a flat, rectangular fill (no border)."""
    _hide_frame(btn.ax)
    recolor_button(btn, fill, text_color)
    btn.label.set_fontsize(fontsize)
    btn.label.set_fontweight("bold" if bold else "normal")


def recolor_button(btn: Button, fill: str, text_color: str = INK) -> None:
    """Update an already-styled button's fill/label colors, removing hover overlay."""
    btn.ax.patch.set_facecolor(fill)
    btn.color = fill
    btn.hovercolor = fill
    btn.label.set_color(text_color)


_CARD_UNIT_W = 0.17     # card-width fraction kept free for the unit text


def _draw_indicator_card(fig: Figure, rect: Sequence[float], label: str, unit: str,
                         value_color: str = INK):
    """
    Create a dedicated Axes styled as an indicator card (caption + big
    colored value + unit, with a small source tag left of the unit).
    *rect* is its initial [x0, y0, w, h] in figure-fraction — pin it to a
    fixed pixel size/position afterward so it survives window resizes like
    a button.
    Returns (card_ax, value_text, tag_text).
    """
    card_ax = fig.add_axes(rect)
    card_ax.set_xticks([])
    card_ax.set_yticks([])
    _hide_frame(card_ax)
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
    # Which test (or "Live") the value came from; right edge leaves room
    # for the unit (up to "gpm").
    tag_text = card_ax.text(1 - pad - _CARD_UNIT_W, 0.32, "", transform=card_ax.transAxes,
                            fontsize=6.5, color=GREY, fontstyle="italic", ha="right", va="center")
    return card_ax, value_text, tag_text


# ===========================================================================
# 3. Pixel-pinned layout
# ===========================================================================
# matplotlib positions widgets in figure fractions, so a button grows and
# drifts when the window is resized.  A "pin" stores a rule that recomputes
# an artist's figure-fraction position from the current window size in
# pixels; every pinned artist is re-placed on each resize_event.  Axes and
# Text both expose set_position(), so one registry serves both.
_PositionRule = Callable[[float, float], Sequence[float]]   # (w_px, h_px) -> position


def _pin(fig: Figure, artist, rule: _PositionRule) -> None:
    """Keep *artist* (an Axes or Text) at ``rule(w_px, h_px)`` on every
    resize, and apply it now.  Re-pinning an artist replaces its old rule
    in place, so earlier-pinned artists are still placed first."""
    entries = getattr(fig, "_pinned_artists", None)
    if entries is None:
        entries = fig._pinned_artists = []
        fig.canvas.mpl_connect("resize_event", lambda _evt: _reposition_pinned(fig))

    for i, (existing, _rule) in enumerate(entries):
        if existing is artist:
            entries[i] = (artist, rule)
            break
    else:
        entries.append((artist, rule))

    _reposition_pinned(fig)


def _reposition_pinned(fig: Figure) -> None:
    w_px, h_px = fig.get_size_inches() * fig.dpi
    if w_px <= 0 or h_px <= 0:
        return
    for artist, rule in fig._pinned_artists:
        # One bad/stale entry must not stop the rest from repositioning, nor
        # raise out of the resize_event callback.
        try:
            artist.set_position(rule(w_px, h_px))
        except Exception as exc:
            print(f"[Plotter] pinned reposition failed for {artist!r}: {exc}")


def _above_left(ref_ax: Axes, x_offset_px: float, gap_px: float,
                w_px: float, h_px: float) -> Tuple[float, float]:
    """Figure-fraction point *x_offset_px* right of *ref_ax*'s left edge and
    *gap_px* above its top edge."""
    ref_bbox = ref_ax.get_position()
    return ref_bbox.x0 + x_offset_px / w_px, ref_bbox.y1 + gap_px / h_px


def _pin_axes_top_right(fig: Figure, ax: Axes, *, width_px: float, height_px: float,
                        right_px: float, top_px: float) -> None:
    """Anchor *ax* to a fixed pixel box measured from the top-right corner of *fig*."""
    def rule(w_px, h_px):
        x0 = 1.0 - (right_px + width_px) / w_px
        y0 = 1.0 - (top_px + height_px) / h_px
        return [x0, y0, width_px / w_px, height_px / h_px]

    _pin(fig, ax, rule)


def _pin_axes_above_left(fig: Figure, ax: Axes, ref_ax: Axes, *, width_px: float,
                         height_px: float, x_offset_px: float = 0.0, gap_px: float) -> None:
    """Anchor *ax* to a fixed pixel size above *ref_ax*'s top-left corner."""
    def rule(w_px, h_px):
        x0, y0 = _above_left(ref_ax, x_offset_px, gap_px, w_px, h_px)
        return [x0, y0, width_px / w_px, height_px / h_px]

    _pin(fig, ax, rule)



def pin_axes_flush(fig: Figure, ax: Axes, *, width_px: float, height_px: float,
                   right_of: Optional[Axes] = None, gap_right_px: float = 0.0,
                   above: Axes, gap_top_px: float = 0.0) -> None:
    """
    Anchor *ax* to a fixed pixel size, flush against other (fraction-based)
    axes so the alignment holds at any window size: its bottom edge sits
    *gap_top_px* above *above*'s top edge, and its right edge is either
    *gap_right_px* left of *right_of* or flush with *above*'s right edge.
    """
    def rule(w_px, h_px):
        above_bbox = above.get_position()
        if right_of is not None:
            x1 = right_of.get_position().x0 - gap_right_px / w_px
        else:
            x1 = above_bbox.x1
        x0 = x1 - width_px / w_px
        y0 = above_bbox.y1 + gap_top_px / h_px
        return [x0, y0, width_px / w_px, height_px / h_px]

    _pin(fig, ax, rule)


# ===========================================================================
# 4. Toolbar add-ons (status lamp and plot-loop timing; Tk and Qt)
# ===========================================================================
_LampSetter = Callable[[str, str], None]      # set_status(name, detail="")


def _tk_toolbar(fig: Figure):
    """Return the figure's Tk navigation toolbar, or None on other backends."""
    toolbar = getattr(getattr(fig.canvas, "manager", None), "toolbar", None)
    if toolbar is None or not hasattr(toolbar, "winfo_children"):
        return None
    return toolbar


def _qt_toolbar(fig: Figure):
    """Return the figure's Qt navigation toolbar (a QToolBar), or None."""
    toolbar = getattr(getattr(fig.canvas, "manager", None), "toolbar", None)
    if toolbar is None or not hasattr(toolbar, "addWidget") or hasattr(toolbar, "winfo_children"):
        return None
    return toolbar


def _keep_min_size(fig: Figure) -> None:
    """Make the graph's size at startup its least size, so the window cannot be
    resized smaller than it opened.  With the dock pane unfolded, the window's
    least width is then the graph's plus the pane's."""
    canvas = fig.canvas
    if hasattr(canvas, "setMinimumSize"):                # Qt
        canvas.setMinimumSize(canvas.size())
    elif hasattr(canvas, "get_tk_widget"):               # Tk: the whole window, pane folded
        root = canvas.get_tk_widget().winfo_toplevel()

        def apply() -> None:
            # Only once the window is on screen: before that Tk reports a
            # placeholder size.  The dock pane adds its width while unfolded.
            if not root.winfo_ismapped():
                root.after(50, apply)
                return
            root.update_idletasks()
            extra = getattr(root, "pane_min_width", 0)
            root.minsize(root.winfo_width() - extra, root.winfo_height())
            root.base_min_size = root.minsize()
            if extra:
                root.minsize(root.base_min_size[0] + extra, root.base_min_size[1])

        root.after_idle(apply)


def _qt_push_right(toolbar) -> None:
    """Make widgets added to a Qt toolbar from now on sit at its right end."""
    from matplotlib.backends.qt_compat import QtWidgets

    if not hasattr(toolbar, "locLabel"):            # matplotlib's expanding label already does it
        spacer = QtWidgets.QWidget(toolbar)
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                             QtWidgets.QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)


def _add_qt_toolbar_label(toolbar, color: str = INK):
    """Add a bold text label to a Qt toolbar (after anything added before
    it). Returns the QLabel."""
    from matplotlib.backends.qt_compat import QtWidgets

    label = QtWidgets.QLabel(toolbar)
    label.setStyleSheet(f"color: {color}; font-weight: bold;")
    label.setContentsMargins(0, 0, 14, 0)
    toolbar.addWidget(label)
    return label


def _qt_toolbar_text(toolbar) -> str:
    """Text color that reads clearly on the Qt toolbar: white when Windows'
    dark theme makes it dark, else the usual ink."""
    from matplotlib.backends.qt_compat import QtGui

    background = toolbar.palette().color(QtGui.QPalette.ColorRole.Window)
    return WHITE if background.lightness() < 128 else INK


def _add_qt_status_lamp(toolbar, colors: Dict[str, str], initial: str) -> _LampSetter:
    """Add a "● STATUS" lamp to a Qt toolbar (after anything added before
    it); the detail is its tooltip.  Returns set_status(name, detail="");
    unknown names show in GREY."""
    from html import escape
    from matplotlib.backends.qt_compat import QtWidgets

    label = QtWidgets.QLabel(toolbar)
    label.setContentsMargins(0, 0, 8, 0)
    toolbar.addWidget(label)
    shown: List[Tuple[str, str]] = []
    detail_color = _qt_toolbar_text(toolbar)

    def set_status(name: str, detail: str = "") -> None:
        if shown and shown[0] == (name, detail):
            return                                   # unchanged: don't touch the widget
        shown[:] = [(name, detail)]
        color = colors.get(name, GREY)
        # The dot carries the state's color; the words are in the toolbar's
        # clear text color (white on a dark toolbar).
        text = (f'<span style="color:{color}; font-size:15pt">&#9679;</span>&nbsp;'
                f'<b style="color:{detail_color}">{escape(name.upper())}</b>')
        label.setText(text)
        label.setToolTip(detail)

    set_status(initial)
    return set_status


def _style_toolbar(toolbar) -> None:
    """Recolor the Tk navigation toolbar (and all its children) to match the theme."""
    def recolor(widget) -> None:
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
            recolor(child)

    recolor(toolbar)


def _add_status_lamp(toolbar, colors: Dict[str, str], initial: str) -> _LampSetter:
    """Pack a "● STATUS" lamp at the Tk toolbar's right edge (the detail is
    not shown).  Returns set_status(name, detail=""); unknown names show in GREY."""
    import tkinter as tk

    frame = tk.Frame(toolbar, background=PANEL)
    frame.pack(side=tk.RIGHT, padx=(0, 4))

    dot = tk.Label(frame, text="●", background=PANEL, font=("TkDefaultFont", 11))
    dot.grid(row=0, column=0, padx=(0, 3))
    text = tk.Label(frame, font=("TkDefaultFont", 9, "bold"), background=PANEL)
    text.grid(row=0, column=1, sticky="w")
    shown: List[Tuple[str, str]] = []

    def set_status(name: str, detail: str = "") -> None:
        if shown and shown[0] == (name, detail):
            return                                   # unchanged: don't touch the widgets
        shown[:] = [(name, detail)]
        color = colors.get(name, GREY)
        dot.configure(foreground=color)
        text.configure(text=name.upper(), foreground=color)

    set_status(initial)
    return set_status


def _add_toolbar_label(toolbar, color: str = INK):
    """Pack a bold text Label on the toolbar's right side (left of anything
    packed there before it). Returns the Tk Label."""
    import tkinter as tk

    frame = tk.Frame(toolbar, background=PANEL)
    frame.pack(side=tk.RIGHT, padx=(0, 4))
    label = tk.Label(frame, text="", font=("TkDefaultFont", 9, "bold"),
                     foreground=color, background=PANEL)
    label.grid(row=0, column=0, padx=(0, 0), sticky="w")
    return label


# ===========================================================================
# 5. PlotSpec / AxisSpec
# ===========================================================================
@dataclass(frozen=True)
class AxisSpec:
    """One axis and its readout card."""
    name: str               # axis title, e.g. "Spool Position" (shown as "Spool Position (in)")
    unit: str               # e.g. "in"
    half_range: float       # the axis view is ±half_range (fixed, or the empty plot's view with autoscale)
    card: str               # readout card caption, e.g. "Spool Pos."
    fmt: str = "{:.3f}"     # readout format
    color: str = "#0F1620"  # readout value color

    @property
    def label(self) -> str:
        return f"{self.name} ({self.unit})" if self.unit else self.name


@dataclass(frozen=True)
class PlotSpec:
    """What an application's XY plot shows."""
    title: str                              # window title before a test sets one
    x: AxisSpec
    left: AxisSpec                          # primary Y axis (ax)
    right: AxisSpec                         # secondary Y axis (right_ax, a twin of ax)
    left_series_ids: frozenset = frozenset()   # series drawn on the left axis; the rest on the right
    autoscale: bool = False                 # fit the axes to the data, or keep ±half_range
    right_guides: Tuple[float, ...] = ()    # dashed guide levels on the right axis (minor gridlines)
    quadrant_labels: Dict[str, Tuple[float, float]] = field(default_factory=dict)  # text -> axes fraction
    header_marker: str = ""                 # clear() keeps the results box up to the line holding this
    zero_button: bool = True                # "Zero" button after the X card (display only)


# ===========================================================================
# 6. PlotWindow
# ===========================================================================
# Status lamp states (see PlotWindow.set_daq_status).
_LAMP_COLORS: Dict[str, str] = {
    "Acquiring":   BLUE,
    "DAQ Ready":   GREEN,
    "DAQ Offline": AMBER,
    "Standby":     GREY,
}

# Widget row above the graph, in pixels.
_ROW_GAP_PX   = 8      # gap between the graph's top edge and the widget row
_CARD_W_PX    = 160    # X card
_READING_CARD_W_PX = 145   # left / right reading cards (row still clears the test selector at 1000 px)
_ZERO_W_PX    = 50     # Zero button next to the X card
_CARD_H_PX    = 34
_CARD_GAP_PX  = 10     # horizontal gap between cards
_PANE_BTN_W_PX     = 34    # dock pane (arrow) button, right of Start; row height (_CARD_H_PX)
_PANE_BTN_RIGHT_PX = 10    # its gap from the graph area's right edge
_PANE_BTN_GAP_PX   = 8     # least gap from the Start button (narrow windows)

# A full canvas redraw costs ~100 ms here (mostly text rendering).  After
# each redraw, wait at least this multiple of its cost before the next, so
# the GUI stays free for window moves/resizes and input between redraws.
_DRAW_HEADROOM = 1.5
# Between sweeps, live DAQ readouts refresh at most this often (seconds):
# each refresh costs a full redraw, and 2 Hz is easy to read.
_IDLE_READ_S = 0.5

# Annotation placement (see PlotWindow.arrange_annotations).
_LABEL_GAP_PX = 6      # minimum clearance between a label and other text
_DATA_PAD_PX  = 6      # data within this distance of a label counts as covered (allows for marker size / line width)
_MIN_ARROW_PX = 20     # keep at least this gap between a label and its point
# A label's original offset sets its direction; positions are tried in that
# direction first, then mirrored left/right, up/down, and both, each at these
# multiples of the original distance (closest first).
_LABEL_DIRECTIONS: Tuple[Tuple[int, int], ...] = ((1, 1), (-1, 1), (1, -1), (-1, -1))
_LABEL_SCALES: Tuple[float, ...] = (0.35, 0.5, 0.65, 0.8, 1.0, 1.3, 1.7)
_FLIP_HA = {"left": "right", "right": "left"}
_FLIP_VA = {"top": "bottom", "bottom": "top"}

SeriesKey = int | str          # raw int for live data; str for overlay artists
DataPoint = Tuple[SeriesKey, float, float, float, float]   # id, x, y, left reading, right reading
LabelLayout = Tuple[Tuple[float, float], str, str]         # (xyann offset in points, ha, va)


class _LabelCandidate(NamedTuple):
    """One scored label position (see PlotWindow._place_label)."""
    tier:    int        # 0 clean + original direction, 1 clean, 2 original direction + no clash, 3 other
    clashes: int        # leaves the plot (1) + overlapped text boxes
    covered: int        # plotted points / line samples under the label
    gap:     float      # px from the arrow tip to the label box
    layout:  LabelLayout
    box:     Bbox


class _SettableText(Protocol):
    def set_text(self, s: str) -> None: ...


class _TkLabelText:
    """Adapts a Tk Label to the same `.set_text(...)` interface as a
    matplotlib Text, so callers don't need to care which one they have."""

    def __init__(self, label) -> None:
        self._label = label

    def set_text(self, s: str) -> None:
        self._label.configure(text=s)


class _QtLabelText:
    """Adapts a Qt QLabel to the same `.set_text(...)` interface."""

    def __init__(self, label) -> None:
        self._label = label

    def set_text(self, s: str) -> None:
        self._label.setText(s)



def _empty_series() -> Dict[str, list]:
    return {"X": [], "Y": []}


def _keep_header(text: str, marker: str) -> str:
    """Return *text* up to and including its first line holding *marker*
    (all of it when there is none, or no marker), newline-terminated."""
    kept: List[str] = []
    for line in text.split("\n"):
        kept.append(line)
        if marker and marker in line:
            break
    return "\n".join(kept) + "\n"


class PlotWindow:
    """Live XY plot window with a QMH-style background command loop."""

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def __init__(self, spec: PlotSpec, update_interval: int = 10) -> None:
        """
        Args:
            spec:            what the plot shows: axes, readout cards, ranges,
                             guides, and which series use the left axis.
            update_interval: GUI timer interval in milliseconds (how often
                             queued data is taken in; redraws are paced
                             separately — see _redraw_if_needed).
        """
        self.spec = spec
        self._interval = update_interval
        self._left_ids = frozenset(spec.left_series_ids)

        self._init_state()
        self._build_figure()
        self._build_axes()
        self._build_header()
        self._build_indicators()
        self._build_run_button()
        self._build_pane_button()        # after Start: it is placed beside it
        self._start_background_thread()
        self._start_animation()

    def _init_state(self) -> None:
        """Data stores, queues, thread events, and host-provided callbacks."""
        # series_data: persistent store for every plotted series
        self.series_data: Dict[SeriesKey, Dict[str, list]] = {}
        # lines: matplotlib artists keyed by series_id (live lines + overlays)
        self.lines: Dict[SeriesKey, plt.Line2D] = {}
        # dynamic_annotations: post-sweep artist list (cleared on reset)
        self.dynamic_annotations: List[plt.Annotation] = []

        self.is_running: bool = False
        self._last_draw: float = 0.0          # perf_counter() of the last redraw
        self._draw_cost: float = 0.0          # seconds the last redraw took
        self._last_idle_read: float = 0.0     # perf_counter() of the last idle DAQ read
        self._base_window_title: str = self.spec.title
        self._part_info: str = ""             # "P/N: … | S/N: …", shown in the window title
        self._last_timestamp: str = ""

        # Host hooks (all optional; set by e.g. XYPlotter):
        # idle_reader() -> (x, left, right) is polled every frame while no
        # sweep is running, so the indicators show live sensor values between
        # tests instead of "--".
        self.idle_reader: Optional[Callable[[], Tuple[float, float, float]]] = None
        # is_channels_ready() -> bool drives the lamp's "DAQ Ready" vs.
        # "DAQ Offline" state while idle.
        self.is_channels_ready: Optional[Callable[[], bool]] = None
        # hardware_detail() -> str is shown next to the lamp, e.g.
        # "PXI_4300 not connected · sweeps replay simulation files".
        self.hardware_detail: Optional[Callable[[], str]] = None
        # series_labels[series_id] names the test a series belongs to; it
        # tags readings on the left/right cards (e.g. "PG", "Leak").
        self.series_labels: Dict[SeriesKey, str] = {}
        # on_toggle_pane() runs when the dock pane (arrow) button is clicked.
        self.on_toggle_pane: Optional[Callable[[], None]] = None

        # Thread-safe queues
        self.data_queue:  queue.Queue[DataPoint] = queue.Queue()
        self.event_queue: queue.Queue[dict]      = queue.Queue()

        # Display-only shifts (see set_display_offset): (dx, dy) per owning
        # series, which overlays and annotations follow.  series_data always
        # keeps the measured values (they are what gets logged).
        self._display_offsets: Dict[SeriesKey, Tuple[float, float]] = {}
        self._overlay_owner:   Dict[SeriesKey, SeriesKey] = {}    # overlay key -> owner
        # Series drawn live with baseline(data) on 0 (see zero_series_live).
        self._live_zero: Dict[SeriesKey, Callable[[Optional[np.ndarray]], Optional[float]]] = {}
        self._arrange_pending: bool = False       # set on resize, done on the next frame

        # Thread lifecycle
        self._stop_event = threading.Event()
        self.abort_event = threading.Event()

    def _build_figure(self) -> None:
        """Figure, primary axes, window title, toolbar styling/lamp, canvas events."""
        self.fig: Figure
        self.ax:  Axes
        self.fig, self.ax = plt.subplots(figsize=(10, 5), dpi=100)
        self.fig.subplots_adjust(top=0.9, bottom=0.1, left=0.1, right=0.92)
        self.ax.grid(False)
        if self.fig.canvas.manager is not None:
            self.fig.canvas.manager.set_window_title(self._base_window_title)

        self._toolbar = _tk_toolbar(self.fig)            # Tk only: also hosts readouts
        qt_toolbar = _qt_toolbar(self.fig)
        self._set_daq_status: _LampSetter
        self._qt_timing_label = None                     # Qt: plot-loop timing, left of the lamp
        if self._toolbar is not None:
            _style_toolbar(self._toolbar)
            self._set_daq_status = _add_status_lamp(self._toolbar, _LAMP_COLORS, initial="Standby")
        elif qt_toolbar is not None:
            _qt_push_right(qt_toolbar)
            self._qt_timing_label = _add_qt_toolbar_label(qt_toolbar, color=_qt_toolbar_text(qt_toolbar))
            self._set_daq_status = _add_qt_status_lamp(qt_toolbar, _LAMP_COLORS, initial="Standby")
        else:
            self._set_daq_status = lambda _status, _detail="": None

        self.fig.canvas.mpl_connect("close_event", self._on_close)
        self.fig.canvas.mpl_connect("key_press_event", self._on_key)
        # Label offsets are in points but the data scales with the window,
        # so re-check annotation clearance after a resize (see _on_resize).
        self.fig.canvas.mpl_connect("resize_event", self._on_resize)
        _keep_min_size(self.fig)

    def _build_axes(self) -> None:
        """Left (primary) axis, right axis, quadrant labels, guides, and the
        live-point markers.

        With spec.autoscale, every axis autoscales to what is drawn (see
        _autoscale) and the spec ranges (±half_range) are only the view of
        the empty plot until the first samples arrive.  Without it, the spec
        ranges are fixed."""
        spec = self.spec
        ax = self.ax
        ax.set_xlabel(spec.x.label)
        ax.set_ylabel(spec.left.label)

        self.right_ax: Axes = ax.twinx()
        self.right_ax.set_ylabel(spec.right.label)
        self.right_ax.grid(False)
        self._show_default_view()

        # Guides on the right axis, drawn as minor gridlines rather than
        # lines: an axhline counts toward the data limits and would hold the
        # autoscaled axis open.  A guide outside the view is simply not drawn.
        self.right_ax.yaxis.set_minor_locator(FixedLocator(list(spec.right_guides)))
        self.right_ax.yaxis.remove_overlapping_locs = False   # keep a guide that lands on a major tick
        self.right_ax.tick_params(axis="y", which="minor", length=0)
        self.right_ax.grid(True, axis="y", which="minor", color=GRID, linestyle="--", linewidth=1)

        # Disable the toolbar's "x=... y=..." cursor readout — the indicators
        # and live markers cover that need.
        ax.format_coord = lambda x, y: ""
        self.right_ax.format_coord = lambda x, y: ""

        for label, (x, y) in spec.quadrant_labels.items():
            ax.annotate(label, xy=(x, y), xycoords="axes fraction",
                        fontsize=14, fontweight="bold", color=GREY,
                        ha="center", va="center")

        # Live tracking dots for the newest sample of the active sweep
        self.live_point_ax, = ax.plot([], [], marker="o", color=RED, markersize=5, zorder=10)
        self.live_point_right, = self.right_ax.plot([], [], marker="o", color=RED, markersize=5, zorder=10)

    def _build_header(self) -> None:
        """Result text box and plot-loop timing readout.  (P/N and S/N are
        shown in the window title — see set_part_info.)"""
        # Result/info text, pinned to the upper-right corner of the axes
        self.part_text = self.ax.text(
            0.98, 0.95, "",
            transform=self.ax.transAxes,
            fontsize=10, family="monospace",
            verticalalignment="top", horizontalalignment="right",
            multialignment="left", color=INK,
            bbox=dict(boxstyle="square,pad=0.5",
                      facecolor=PLOT_BG, edgecolor="none", linewidth=0),
        )

        # Timing diagnostic — on the toolbar (left of the status lamp) when
        # there is one (Tk or Qt); otherwise as figure text in the bottom-right corner.
        self.timing_text: _SettableText
        if self._toolbar is not None:
            self.timing_text = _TkLabelText(_add_toolbar_label(self._toolbar, color=INK))
            self.timing_text.set_text("Plot Loop: -- ms")
        elif self._qt_timing_label is not None:
            self.timing_text = _QtLabelText(self._qt_timing_label)
            self.timing_text.set_text("Plot Loop: -- ms")
        else:
            self.timing_text = self.fig.text(
                0.998, 0.03, "Plot Loop: -- ms",
                fontsize=8, family="monospace", fontweight="bold",
                verticalalignment="bottom", horizontalalignment="right", color=GREY,
            )

    def _build_indicators(self) -> None:
        """Live readouts in the row above the graph, on every backend:
        [X card] [Zero] [left card] [right card].  (The dock pane
        button sits right of Start: see _build_pane_button.)

        Cards are anchored a fixed gap above the graph's top edge (not the
        figure's), so they never drift into the plot on short windows.
        """
        self._indicator_values: Dict[str, _SettableText] = {}
        self._indicator_tags: Dict[str, Text] = {}       # source tag per card

        x_offset = 0
        spec = self.spec
        for key, axis in (("x", spec.x), ("left", spec.left), ("right", spec.right)):
            width = _CARD_W_PX if key == "x" else _READING_CARD_W_PX
            card_ax, value_text, tag_text = _draw_indicator_card(
                self.fig, [0.1, 0.9, 0.1, 0.05], axis.card, axis.unit, axis.color
            )
            _pin_axes_above_left(
                self.fig, card_ax, self.ax, width_px=width, height_px=_CARD_H_PX,
                x_offset_px=x_offset, gap_px=_ROW_GAP_PX,
            )
            self._indicator_values[key] = value_text
            self._indicator_tags[key] = tag_text
            x_offset += width + _CARD_GAP_PX

            if key == "x" and spec.zero_button:    # Zero button right after the X card
                ax_zero = self.fig.add_axes([0.1, 0.9, 0.05, 0.05])
                self.btn_zero_x = Button(ax_zero, "Zero")
                self.btn_zero_x.on_clicked(self._zero_x)
                style_button(self.btn_zero_x, fill=PANEL_2, text_color=INK,
                             bold=False, fontsize=8)
                _pin_axes_above_left(
                    self.fig, ax_zero, self.ax, width_px=_ZERO_W_PX, height_px=_CARD_H_PX,
                    x_offset_px=x_offset, gap_px=_ROW_GAP_PX,
                )
                x_offset += _ZERO_W_PX + _CARD_GAP_PX

    def _build_pane_button(self) -> None:
        """Arrow button right of the Start button, near the right edge, in
        line with the indicator row; calls on_toggle_pane.  Built after the
        Start button, so on a resize it is placed after it (pins are applied
        in order)."""
        ax_pane = self.fig.add_axes([0.01, 0.9, 0.04, 0.06])
        self.btn_pane = Button(ax_pane, "")
        self.btn_pane.on_clicked(self._toggle_pane)
        style_button(self.btn_pane, fill=PANEL_2, text_color=INK, fontsize=10)
        self.set_pane_open(False)

        def rule(w_px, h_px):
            # Near the window's right edge (never closer to Start than
            # _PANE_BTN_GAP_PX), with the row's height and bottom, so its top
            # and bottom line up with Start and the indicator cards.
            x0 = max(1.0 - (_PANE_BTN_RIGHT_PX + _PANE_BTN_W_PX) / w_px,
                     self.btn_run.ax.get_position().x1 + _PANE_BTN_GAP_PX / w_px)
            y0 = self.ax.get_position().y1 + _ROW_GAP_PX / h_px
            return [x0, y0, _PANE_BTN_W_PX / w_px, _CARD_H_PX / h_px]

        _pin(self.fig, ax_pane, rule)

    def set_pane_open(self, is_open: bool) -> None:
        """Point the arrow the way the next click moves the pane's edge:
        left to unfold the dock pane, right to fold it."""
        self.btn_pane.label.set_text(">>" if is_open else "<<")
        self.fig.canvas.draw_idle()

    def _toggle_pane(self, _event) -> None:
        """Arrow button: hand off to the host (on_toggle_pane)."""
        if callable(self.on_toggle_pane):
            try:
                self.on_toggle_pane()
            except Exception as exc:
                print(f"[Plotter] on_toggle_pane failed: {exc}")

    def _build_run_button(self) -> None:
        """Start/Stop button, pinned to the figure's top-right corner."""
        ax_run = self.fig.add_axes([0.80, 0.93, 0.12, 0.05])
        self.btn_run = Button(ax_run, "Start")
        self.btn_run.on_clicked(self._toggle_run)
        style_button(self.btn_run, fill=GREEN, text_color=WHITE, bold=False, fontsize=9)
        _pin_axes_top_right(self.fig, ax_run, width_px=90, height_px=26, right_px=20, top_px=15)

    @property
    def left_series_ids(self) -> frozenset:
        """Series IDs drawn on the left axis rather than the right one."""
        return self._left_ids

    @property
    def stop_event(self) -> threading.Event:
        """Public handle so callers can check/wait without touching internals."""
        return self._stop_event

    # ------------------------------------------------------------------
    # Background command loop (QMH)
    # ------------------------------------------------------------------

    def _start_background_thread(self) -> None:
        self._event_thread = threading.Thread(
            target=self._event_loop, daemon=True
        )
        self._event_thread.start()

    def _event_loop(self) -> None:
        """Service event_queue until EXIT; the get() timeout lets the loop
        notice _stop_event even when no commands arrive."""
        while not self._stop_event.is_set():
            try:
                cmd_dict = self.event_queue.get(timeout=self._interval / 1000.0)
            except queue.Empty:
                continue
            self._handle_command(cmd_dict)

    def _handle_command(self, cmd_dict: dict) -> None:
        cmd = cmd_dict.get("cmd", "")
        if cmd == "START":
            self._clear_data_queue()   # drop stale samples from a previous run
        elif cmd == "EXIT":
            self._stop_event.set()
        # "STOP" needs no work here: stop() has already set abort_event.

    def _clear_data_queue(self) -> None:
        with self.data_queue.mutex:
            self.data_queue.queue.clear()

    # ------------------------------------------------------------------
    # Timer-driven consumer (GUI thread)
    # ------------------------------------------------------------------

    def _start_animation(self) -> None:
        self._timer = self.fig.canvas.new_timer(interval=self._interval)
        self._timer.add_callback(self._update_plot)
        self._timer.start()

    def wait(self, seconds: float) -> None:
        """Let the GUI run for *seconds* (e.g. while a sweep streams in).
        Unlike plt.pause, this does not force a redraw on every call;
        redraws follow _redraw_if_needed's pacing."""
        self.fig.canvas.start_event_loop(seconds)

    def _update_plot(self, _frame=None) -> None:
        """One timer tick.  Never raises: an exception escaping a GUI timer
        callback can stop the timer, which silently freezes the plot."""
        try:
            self._update_plot_impl()
            self._redraw_if_needed()
        except Exception as exc:
            print(f"[Plotter] _update_plot frame failed, skipping: {exc}")

    def _redraw_if_needed(self) -> None:
        """Redraw the canvas only when something on it changed (the figure is
        stale), and no sooner than _DRAW_HEADROOM × the last redraw's cost
        after it — so an idle window costs nothing and a streaming one leaves
        the GUI time to handle window moves and input between redraws."""
        if not self.fig.stale:
            return
        now = time.perf_counter()
        if now - self._last_draw < max(self._interval / 1000.0, _DRAW_HEADROOM * self._draw_cost):
            return
        if self._draw_cost:
            self.timing_text.set_text(f"Plot Loop: {self._draw_cost * 1000:.1f} ms")
        self._last_draw = now
        self.fig.canvas.draw()
        self._draw_cost = time.perf_counter() - now

    def _update_plot_impl(self) -> None:
        self._refresh_window_title()

        newest = self._drain_data_queue()
        if newest is not None:
            self._apply_live_zero()
            for sid in self.lines:
                self._redraw_line(sid)
            self._show_live_sample(*newest)
            self._autoscale()
        elif not self.is_running:
            self._poll_idle()

        if self._arrange_pending:
            self._arrange_pending = False
            self.arrange_annotations()

    def _drain_data_queue(self) -> Optional[DataPoint]:
        """Append every queued sample to series_data; return the newest one
        (None when the queue was empty)."""
        newest: Optional[DataPoint] = None
        while True:
            try:
                series_id, x, y, left, right = self.data_queue.get_nowait()
            except queue.Empty:
                return newest
            self._ensure_series(series_id)
            self.series_data[series_id]["X"].append(x)
            self.series_data[series_id]["Y"].append(y)
            newest = (series_id, x, y, left, right)

    def _apply_live_zero(self) -> None:
        """Keep each live-zeroed series drawn with its baseline on 0."""
        for series_id, baseline in self._live_zero.items():
            base = baseline(self.get_series_xy(series_id))
            if base is not None:
                self._set_offset(series_id, 0.0, -base)

    def _show_live_sample(self, series_id: SeriesKey, x: float, y: float,
                          left: float, right: float) -> None:
        """Move the live marker to the newest sample (where it is drawn,
        including any display shift) and update the readouts (measured values).
        A sample without a position or value (NaN: no DAQ reading) is skipped."""
        if not (x == x and y == y):
            return
        dx, dy = self._offset_of(series_id)
        if series_id in self._left_ids:
            self.live_point_ax.set_data([x + dx], [y + dy])
            self.live_point_right.set_data([], [])
        else:
            self.live_point_right.set_data([x + dx], [y + dy])
            self.live_point_ax.set_data([], [])
        self._show_readings(x, left, right, source=self.series_labels.get(series_id, ""))

    def _poll_idle(self) -> None:
        """Between sweeps: refresh the lamp and, when the DAQ channels are
        ready, show live sensor readings.  Without a ready DAQ the readouts
        keep their last values (e.g. the end of the last sweep) instead of
        showing a disconnected DAQ's zeros.

        Only runs while is_running is False so this never reads the same
        nidaqmx Task as the sweep thread.  Errors are logged and swallowed —
        see _update_plot for why nothing may escape a frame."""
        ready = True                      # no readiness hook: assume the reader is live
        if callable(self.is_channels_ready):
            try:
                ready = bool(self.is_channels_ready())
            except Exception as exc:
                print(f"[Plotter] is_channels_ready failed: {exc}")
                ready = False
            self.set_daq_status("DAQ Ready" if ready else "DAQ Offline", self._hardware_detail())
        if not ready or not callable(self.idle_reader):
            return
        now = time.perf_counter()
        if now - self._last_idle_read < _IDLE_READ_S:
            return
        self._last_idle_read = now

        try:
            x, left, right = self.idle_reader()
        except Exception as exc:
            print(f"[Plotter] idle_reader failed, skipping this frame: {exc}")
        else:
            if x != x and left != left and right != right:
                return                    # no reading yet (all NaN): keep the readouts
            self._show_readings(x, left, right, source="Live")

    def _show_readings(self, x: float, left: float, right: float, source: str = "") -> None:
        """Write the X, left and right cards; left and right are tagged with
        *source* (the test, or "Live").  A NaN reading means "not measured":
        that card keeps its last value and tag."""
        if x == x:                        # not NaN
            self._indicator_values["x"].set_text(self.spec.x.fmt.format(x))
        for key, value, axis in (("left", left, self.spec.left), ("right", right, self.spec.right)):
            if value == value:            # not NaN
                self._indicator_values[key].set_text(axis.fmt.format(value))
                self._indicator_tags[key].set_text(source)

    def _refresh_window_title(self, force: bool = False) -> None:
        """Show "<base title> | P/N: … | S/N: … | <timestamp>"; only touches
        the window when the second changes (or *force*)."""
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        if not force and timestamp == self._last_timestamp:
            return
        self._last_timestamp = timestamp
        if self.fig.canvas.manager is not None:
            parts = (self._base_window_title, self._part_info, timestamp)
            self.fig.canvas.manager.set_window_title(" | ".join(p for p in parts if p))

    def _ensure_series(self, series_id: SeriesKey) -> None:
        """Create series_data entry and a blank Line2D on first encounter."""
        if series_id in self.series_data:
            return
        self.series_data[series_id] = _empty_series()
        ax = self.ax if series_id in self._left_ids else self.right_ax
        line, = ax.plot(
            [], [], marker="s", markersize=3, color=GREY,
            linewidth=0, markerfacecolor="white", markeredgecolor=GREY,
        )
        self.lines[series_id] = line

    # ------------------------------------------------------------------
    # Public control API
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start (or resume) data acquisition."""
        self.is_running = True
        self.abort_event.clear()
        self._paint_run_button("Stop", fill=RED, text_color=WHITE)
        self.set_daq_status("Acquiring", self._hardware_detail())
        self.event_queue.put({"cmd": "START"})

    def stop(self) -> None:
        """Pause data acquisition without resetting state (the readouts keep
        their last values)."""
        self.is_running = False
        self.abort_event.set()
        self._paint_run_button("Start", fill=GREEN, text_color=WHITE)
        self._clear_live_markers()
        self.event_queue.put({"cmd": "STOP"})

    def set_idle(self) -> None:
        """Disable the run button after a test completes."""
        self._leave_running(button_enabled=False)

    def set_ready(self) -> None:
        """Re-enable the run button (e.g. after loading new data)."""
        self._leave_running(button_enabled=True)

    def clear(self, _event=None) -> None:
        """Reset all plotted data, annotations, and result text."""
        self.set_ready()

        for key in self.series_data:
            self.series_data[key] = _empty_series()
            if key in self.lines:
                self.lines[key].set_data([], [])
        self._display_offsets.clear()
        self._overlay_owner.clear()
        self._live_zero.clear()
        self._show_default_view()

        for ann in self.dynamic_annotations:
            try:
                ann.remove()
            except ValueError:
                pass
        self.dynamic_annotations.clear()

        self._clear_data_queue()
        self.part_text.set_text(_keep_header(self.part_text.get_text(), self.spec.header_marker))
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
        owner: Optional[SeriesKey] = None,
    ) -> None:
        """Register an overlay line (fit, mask, intercept) so it is tracked.
        An overlay with an *owner* is drawn with that series' display shift."""
        self.series_data[key] = {"X": x, "Y": y}
        self.lines[key] = artist
        if owner is None:
            self._overlay_owner.pop(key, None)
        else:
            self._overlay_owner[key] = owner
        self._autoscale()

    def add_annotation(self, ann: plt.Annotation) -> None:
        """Register a dynamic annotation for lifecycle management.  One
        tagged with a ``series_id`` follows that series' display shift."""
        dx, dy = self._display_offsets.get(getattr(ann, "series_id", None), (0.0, 0.0))
        if dx or dy:
            x, y = ann.xy
            ann.xy = (x + dx, y + dy)
        self.dynamic_annotations.append(ann)

    # ------------------------------------------------------------------
    # Display-only shifts
    # ------------------------------------------------------------------
    # A series, its overlays (add_overlay_series(owner=...)) and its
    # annotations (series_id attribute) are given in measured coordinates
    # and drawn moved together by one (dx, dy).  series_data keeps the
    # measured values, so analysis and the datalog are unaffected.

    def set_display_offset(self, owner: SeriesKey, dx: float, dy: float) -> None:
        """Draw *owner*'s series, overlays and annotations moved by (dx, dy).
        Ends live zeroing of *owner*; clear() resets every shift."""
        self._live_zero.pop(owner, None)
        self._set_offset(owner, dx, dy)
        for sid in self.lines:
            if self._owner_of(sid) == owner:
                self._redraw_line(sid)
        self._autoscale()
        self.fig.canvas.draw_idle()

    def zero_series_live(
        self,
        series_id: SeriesKey,
        baseline: Callable[[Optional[np.ndarray]], Optional[float]],
    ) -> None:
        """While *series_id* streams in, keep it drawn shifted so that
        ``baseline(its (N, 2) data)`` sits on 0 (e.g. analysis.leak_baseline).
        Call before the sweep starts; set_display_offset() ends it."""
        self._live_zero[series_id] = baseline

    def _owner_of(self, series_id: SeriesKey) -> SeriesKey:
        return self._overlay_owner.get(series_id, series_id)

    def _offset_of(self, series_id: SeriesKey) -> Tuple[float, float]:
        return self._display_offsets.get(self._owner_of(series_id), (0.0, 0.0))

    def _set_offset(self, owner: SeriesKey, dx: float, dy: float) -> None:
        """Record *owner*'s shift and move its annotations by the change."""
        ox, oy = self._display_offsets.get(owner, (0.0, 0.0))
        if (dx, dy) == (ox, oy):
            return
        self._display_offsets[owner] = (dx, dy)
        for ann in self.dynamic_annotations:
            if getattr(ann, "series_id", None) == owner:
                x, y = ann.xy
                ann.xy = (x + dx - ox, y + dy - oy)

    def _redraw_line(self, series_id: SeriesKey) -> None:
        """Push series_data[series_id] (plus any display shift) to its line."""
        line = self.lines.get(series_id)
        entry = self.series_data.get(series_id)
        if line is None or entry is None:
            return
        dx, dy = self._offset_of(series_id)
        if dx or dy:
            line.set_data([x + dx for x in entry["X"]], [y + dy for y in entry["Y"]])
        else:
            line.set_data(entry["X"], entry["Y"])

    def _show_default_view(self) -> None:
        """The spec view (±half_range on each axis).  With spec.autoscale,
        autoscaling is left on so the first samples replace it, and an axis
        that gets no data in a run keeps this view.  Without it, autoscaling
        is off and this view stays for the whole run."""
        spec, auto = self.spec, self.spec.autoscale
        self.ax.set_xlim(-spec.x.half_range, spec.x.half_range, auto=auto)
        self.ax.set_ylim(-spec.left.half_range, spec.left.half_range, auto=auto)
        self.right_ax.set_ylim(-spec.right.half_range, spec.right.half_range, auto=auto)
        for axes in (self.ax, self.right_ax):
            # Forget cleared curves, or a pending autoscale brings their range back.
            axes.relim()

    def _autoscale(self) -> None:
        """Fit every axis to what is drawn, display shifts included: x to the
        curves on both axes (they share it), each y axis to its own curves.
        An axis with nothing on it keeps its range.  Autoscaling is switched
        back on first, so a toolbar pan or zoom lasts until the plot next
        changes (new samples, overlays or a display shift).  Does nothing
        when spec.autoscale is off: the axes keep the spec view."""
        if not self.spec.autoscale:
            return
        both = (self.ax, self.right_ax)
        for axes in both:
            axes.relim()             # set_data does not update the data limits
            axes.set_autoscale_on(True)
        for axes in both:            # only after both relims: the shared x uses both
            axes.autoscale_view()

    def arrange_annotations(self) -> None:
        """
        Keep every dynamic annotation's label inside the plot and clear of
        the other labels, the results box, and the quadrant letters.

        Labels are handled in the order they were added and placed as close
        to their point as they can be (see _place_label): the original offset
        gives the direction, and _LABEL_SCALES the distances tried.
        Annotations whose anchor point is outside the plot are skipped
        (matplotlib does not draw them).  Only label positions change —
        never the anchor (arrow tip).
        """
        get_renderer = getattr(self.fig.canvas, "get_renderer", None)
        if get_renderer is None or not self.dynamic_annotations:
            return
        try:
            renderer = get_renderer()
            plot_box = self.ax.get_window_extent(renderer)
            placed = {id(a) for a in self.dynamic_annotations}
            obstacles = [
                self._text_box_px(t, renderer).padded(_LABEL_GAP_PX)
                for ax in (self.ax, self.right_ax) for t in ax.texts
                if id(t) not in placed and t.get_visible() and t.get_text().strip()
            ]
            points = self._data_points_px()
            for ann in self.dynamic_annotations:
                if not self._anchor_in_plot(ann, plot_box):
                    continue
                box = self._place_label(ann, renderer, plot_box, obstacles, points)
                obstacles.append(box.padded(_LABEL_GAP_PX))
        except Exception as exc:
            # Layout is cosmetic; never let it break a test run.
            print(f"[Plotter] arrange_annotations failed: {exc}")
            return
        self.fig.canvas.draw_idle()

    def _text_box_px(self, text: Text, renderer) -> Bbox:
        """Pixel box of *text*, grown by its background box's padding (if any)."""
        box = text.get_window_extent(renderer)
        patch = text.get_bbox_patch()
        if patch is None:
            return box
        pad_pt = text.get_fontsize() * getattr(patch.get_boxstyle(), "pad", 0.3)
        return box.padded(pad_pt * self.fig.dpi / 72.0)

    @staticmethod
    def _anchor_in_plot(ann: plt.Annotation, plot_box: Bbox) -> bool:
        if ann.xycoords != "data" or ann.axes is None:
            return True
        x, y = ann.axes.transData.transform(ann.xy)
        return bool(plot_box.contains(x, y))

    def _data_points_px(self) -> np.ndarray:
        """Pixel positions occupied by plotted series and overlays: every
        data point, plus a point every few pixels along drawn lines (fits,
        PG slope)."""
        chunks = []
        for line in self.lines.values():
            if not isinstance(line, Line2D) or not line.get_visible():
                continue
            xy = np.column_stack((np.asarray(line.get_xdata(), float),
                                  np.asarray(line.get_ydata(), float)))
            xy = xy[np.isfinite(xy).all(axis=1)]
            if not len(xy):
                continue
            px = line.get_transform().transform(xy)
            chunks.append(px)
            if line.get_linestyle() in ("None", "", " ") or line.get_linewidth() <= 0:
                continue
            for a, b in zip(px[:-1], px[1:]):
                n = int(np.hypot(*(b - a)) // 4)
                if n > 1:
                    chunks.append(a + np.linspace(0.0, 1.0, n + 1)[1:-1, None] * (b - a))
        return np.vstack(chunks) if chunks else np.empty((0, 2))

    @staticmethod
    def _place_label(ann: plt.Annotation, renderer, plot_box: Bbox,
                     obstacles: List[Bbox], points: np.ndarray) -> Bbox:
        """
        Move *ann*'s label as close to its point as possible; return its pixel box.

        Positions are every direction × distance in _LABEL_DIRECTIONS ×
        _LABEL_SCALES.  A position *clashes* if it leaves the plot or overlaps
        other text, and *covers* data if plotted points/lines lie under it;
        positions closer than _MIN_ARROW_PX to the point are skipped.  The
        lowest tier wins (see _LabelCandidate), then fewest clashes, least
        data covered, closest:
          0. clean (no clash, no data) in the original direction;
          1. clean in another direction;
          2. original direction, clash-free;
          3. anything else.
        The original direction is scored first; when it already has a usable
        tier-0 position the other directions cannot win and are skipped.
        """
        if not hasattr(ann, "_preferred_layout"):
            ann._preferred_layout = (tuple(ann.xyann), ann.get_ha(), ann.get_va())
        (dx, dy), ha, va = ann._preferred_layout
        tip_x, tip_y = ann.axes.transData.transform(ann.xy) if ann.axes is not None else (0.0, 0.0)

        def score(direction: int, scale: float) -> _LabelCandidate:
            sx, sy = _LABEL_DIRECTIONS[direction]
            layout = ((sx * dx * scale, sy * dy * scale),
                      _FLIP_HA.get(ha, ha) if sx < 0 else ha,
                      _FLIP_VA.get(va, va) if sy < 0 else va)
            ann.xyann = layout[0]
            ann.set_ha(layout[1])
            ann.set_va(layout[2])
            ann.update_positions(renderer)
            box = Text.get_window_extent(ann, renderer)   # label only, not the arrow

            gap = float(np.hypot(max(box.x0 - tip_x, tip_x - box.x1, 0.0),
                                 max(box.y0 - tip_y, tip_y - box.y1, 0.0)))
            outside = not (box.x0 >= plot_box.x0 and box.x1 <= plot_box.x1
                           and box.y0 >= plot_box.y0 and box.y1 <= plot_box.y1)
            clashes = int(outside) + sum(box.overlaps(o) for o in obstacles)
            near = box.padded(_DATA_PAD_PX)
            covered = int(((points[:, 0] >= near.x0) & (points[:, 0] <= near.x1)
                           & (points[:, 1] >= near.y0) & (points[:, 1] <= near.y1)).sum())
            clean = clashes == 0 and covered == 0
            same = direction == 0
            tier = 0 if clean and same else 1 if clean else 2 if same and clashes == 0 else 3
            return _LabelCandidate(tier, clashes, covered, gap, layout, box)

        candidates = [score(0, s) for s in _LABEL_SCALES]
        if not any(c.tier == 0 and c.gap >= _MIN_ARROW_PX for c in candidates):
            candidates += [score(d, s) for d in range(1, len(_LABEL_DIRECTIONS))
                           for s in _LABEL_SCALES]

        usable = [c for c in candidates if c.gap >= _MIN_ARROW_PX] or candidates
        best = min(usable, key=lambda c: (c.tier, c.clashes, c.covered, c.gap))

        xyann, ha_best, va_best = best.layout
        ann.xyann = xyann
        ann.set_ha(ha_best)
        ann.set_va(va_best)
        return best.box

    def set_window_title(self, title: str) -> None:
        self._base_window_title = title
        self._refresh_window_title(force=True)

    def set_part_info(self, part_number: str, serial_number: str) -> None:
        """Show the part/serial number in the window title."""
        self._part_info = f"P/N: {part_number or '—'} | S/N: {serial_number or '—'}"
        self._refresh_window_title(force=True)

    def set_daq_status(self, status: str, detail: str = "") -> None:
        """Switch the toolbar's status lamp to one of "Acquiring", "DAQ Ready",
        "DAQ Offline", or "Standby", with optional *detail* text beside it.
        No-op when there's no Tk or Qt toolbar."""
        self._set_daq_status(status, detail)

    def _hardware_detail(self) -> str:
        if not callable(self.hardware_detail):
            return ""
        try:
            return self.hardware_detail()
        except Exception as exc:
            print(f"[Plotter] hardware_detail failed: {exc}")
            return ""

    # ------------------------------------------------------------------
    # Internal helpers and event handlers
    # ------------------------------------------------------------------

    def _paint_run_button(self, label: str, *, fill: str, text_color: str) -> None:
        self.btn_run.label.set_text(label)
        recolor_button(self.btn_run, fill=fill, text_color=text_color)

    def _leave_running(self, *, button_enabled: bool) -> None:
        """Drop out of the running state, showing "Start" either enabled
        (green) or disabled (greyed out).  The live markers are cleared; the
        readouts hold their last values until live readings or a new run."""
        self.is_running = False
        self.btn_run.set_active(button_enabled)
        if button_enabled:
            self._paint_run_button("Start", fill=GREEN, text_color=WHITE)
        else:
            self._paint_run_button("Start", fill=PANEL, text_color=GREY)
        self.fig.canvas.draw_idle()
        self._clear_live_markers()

    def _clear_live_markers(self) -> None:
        self.live_point_ax.set_data([], [])
        self.live_point_right.set_data([], [])

    def _reset_live_readouts(self) -> None:
        """Clear the live-point markers and the X/left/right readouts."""
        self._clear_live_markers()
        for value_text in self._indicator_values.values():
            value_text.set_text("--")
        for tag_text in self._indicator_tags.values():
            tag_text.set_text("")

    def _toggle_run(self, _event) -> None:
        if self.is_running:
            self.stop()
        else:
            self.start()

    def _zero_x(self, _event) -> None:
        """Reset the X readout to 0 (display only)."""
        self._indicator_values["x"].set_text(self.spec.x.fmt.format(0.0))

    def _on_resize(self, _event) -> None:
        """Label offsets are in points but the data scales with the window,
        so re-arrange labels — once, on the next animation frame, rather
        than for every event of a drag-resize."""
        self._arrange_pending = True

    def _on_close(self, _event) -> None:
        self._stop_event.set()
        self.abort_event.set()
        self.event_queue.put({"cmd": "EXIT"})
        self.is_running = False
        self._timer.stop()

    def _on_key(self, event) -> None:
        key = str(getattr(event, "key", "") or "").lower()
        if key == "f8":
            self._toggle_run(event)
        elif key == "f4":
            try:
                plt.close(self.fig)
            except Exception:
                pass
