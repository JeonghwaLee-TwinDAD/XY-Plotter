"""
xyplotter/chart_page.py
-----------------------
ChartPage — a dock pane page with a chart the application draws; the chart
fills the pane.  Its plot area lines up with the main graph's (align) and its
title is the first info line; in Qt the other lines are the chart's tooltip.
The application says which entry to show (select) and updates it live
(refresh); the page draws only while it is in view.
"""

from __future__ import annotations

import time
from html import escape
from typing import Callable, Hashable, List, Optional, Tuple

from matplotlib.axes import Axes
from matplotlib.figure import Figure

from .dock_pane import PANE_WIDTH
from .window import GREY, INK, PANEL

_CHART_HEIGHT = 320         # starting chart height (px); it then fills the pane
_MIN_SIZE = (PANE_WIDTH - 40, 280)   # least chart size (px), so its labels stay readable
_MARGINS = (58, 14, 30, 48)          # plot area's left, right, top, bottom margins (px) when not aligned
_REFRESH_S = 0.1            # least time between live updates

ChartDraw = Callable[[Axes, Hashable], List[str]]  # draw entry on ax -> info lines (first one is the title)
ChartTrack = Callable[[Axes, Hashable], None]      # update the entry's live artists on ax


class ChartPage:
    """*draw(ax, key)* draws entry *key* and returns its info lines; *track(ax,
    key)* updates its live artists, after each draw and on refresh().  Use on
    the GUI thread."""

    def __init__(self, title: str, draw: ChartDraw, track: Optional[ChartTrack] = None) -> None:
        self.title = title
        self.key: Optional[Hashable] = None          # the entry shown
        self._draw, self._track = draw, track
        self._shown = False
        self._last_refresh = 0.0
        self._guide: Optional[Callable[[], Tuple[int, int]]] = None   # main plot area's (top, bottom), window px
        # The chart's (top in the window, width, height) in px; build_qt gives
        # the widget's, which Qt updates before the figure hears of a resize.
        self._geometry: Callable[[], Optional[Tuple[int, float, float]]] = self._figure_geometry
        fig = Figure(figsize=(PANE_WIDTH / 100, _CHART_HEIGHT / 100), dpi=100, facecolor=PANEL)
        self._ax = fig.add_subplot()
        fig.canvas.mpl_connect("resize_event", lambda _event: self._place())

    def select(self, key: Hashable) -> None:
        """Show entry *key*, redrawn from scratch."""
        self.key = key
        self._redraw()

    def refresh(self, now: bool = False) -> None:
        """Update the live artists.  Cheap to call often: without *now* it
        does nothing until _REFRESH_S has passed since the last update."""
        t = time.perf_counter()
        if not self._shown or self.key is None or not (now or t - self._last_refresh >= _REFRESH_S):
            return
        self._last_refresh = t
        if self._track is not None:
            self._track(self._ax, self.key)
        self._ax.figure.canvas.draw_idle()

    def _redraw(self) -> None:
        if self._shown and self.key is not None:
            lines = self._draw(self._ax, self.key) or [""]
            self._ax.set_title(lines[0], fontsize=9, fontweight="bold", color=INK, pad=4)
            self._set_info(lines)
            self.refresh(now=True)

    def _figure_geometry(self) -> Optional[Tuple[int, float, float]]:
        fig = self._ax.figure
        ratio = getattr(fig.canvas, "device_pixel_ratio", 1) or 1
        return 0, fig.bbox.width / ratio, fig.bbox.height / ratio

    def _place(self) -> None:
        """Put the plot area level with the main graph's, or at the default
        margins when there is no room for that."""
        canvas_top, w, h = self._geometry()
        if w < 50 or h < 50:                    # not laid out yet
            return
        left, right, top, bottom = _MARGINS
        if self._guide is not None:
            guide_top, guide_bottom = self._guide()
            t, b = guide_top - canvas_top, h - (guide_bottom - canvas_top)
            if 18 <= t and 36 <= b and h - t - b >= 100:   # room for the title and the x labels
                top, bottom = t, b
        position = [left / w, bottom / h, 1 - (left + right) / w, 1 - (top + bottom) / h]
        if list(self._ax.get_position().bounds) != position:
            self._ax.set_position(position)
            self._ax.figure.canvas.draw_idle()

    # Dock pane page -------------------------------------------------------
    def set_shown(self, shown: bool) -> None:
        came_into_view = shown and not self._shown
        self._shown = shown
        if came_into_view:
            self._redraw()

    def can_close(self) -> bool:
        return True

    def align(self, guide: Callable[[], Tuple[int, int]]) -> None:
        self._guide = guide
        self._place()

    def build_qt(self):
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.backends.qt_compat import QtCore, QtWidgets

        body = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(4, 0, 4, 0)
        canvas = FigureCanvasQTAgg(self._ax.figure)
        canvas.setMinimumSize(*_MIN_SIZE)
        canvas.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                             QtWidgets.QSizePolicy.Policy.Expanding)
        layout.addWidget(canvas, 1)
        self._geometry = lambda: (canvas.mapTo(canvas.window(), QtCore.QPoint(0, 0)).y(),
                                  canvas.width(), canvas.height())
        self._set_info = lambda lines: canvas.setToolTip(
            f"<b>{escape(lines[0])}</b><br><span style='color:{GREY}'>"
            + "<br>".join(escape(s) for s in lines[1:]) + "</span>")
        return body

    def build_tk(self, parent):
        import tkinter as tk

        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

        body = tk.Frame(parent, background=PANEL)
        widget = FigureCanvasTkAgg(self._ax.figure, master=body).get_tk_widget()
        widget.pack(side="top", fill="both", expand=True, padx=4)
        self._geometry = lambda: (widget.winfo_rooty() - widget.winfo_toplevel().winfo_rooty(),
                                  widget.winfo_width(), widget.winfo_height())
        self._set_info = lambda lines: None     # the title and legend carry it; Tk has no tooltips
        return body
