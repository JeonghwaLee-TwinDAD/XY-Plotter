"""
xyplotter/chart_page.py
-----------------------
ChartPage — a dock pane page with info lines and a small chart the application
draws.  The application says which entry to show (select) and updates it live
(refresh); the page draws only while it is in view.
"""

from __future__ import annotations

import time
from html import escape
from typing import Callable, Hashable, List, Optional

from matplotlib.axes import Axes
from matplotlib.figure import Figure

from .dock_pane import PANE_WIDTH
from .window import GREY, PANEL

_CHART_HEIGHT = 320         # chart height (px); the space below it stays empty
_REFRESH_S = 0.1            # least time between live updates

ChartDraw = Callable[[Axes, Hashable], List[str]]  # draw entry on ax -> info lines (first one bold)
ChartTrack = Callable[[Axes, Hashable], None]      # update the entry's live artists on ax


class ChartPage:
    """*draw(ax, key)* draws entry *key* and returns the info lines shown above
    the chart; *track(ax, key)* updates its live artists, after each draw and
    on refresh().  Use on the GUI thread."""

    def __init__(self, title: str, draw: ChartDraw, track: Optional[ChartTrack] = None) -> None:
        self.title = title
        self.key: Optional[Hashable] = None          # the entry shown
        self._draw, self._track = draw, track
        self._shown = False
        self._last_refresh = 0.0
        fig = Figure(figsize=(PANE_WIDTH / 100, _CHART_HEIGHT / 100), dpi=100, facecolor=PANEL)
        fig.subplots_adjust(left=0.16, right=0.97, top=0.91, bottom=0.15)
        self._ax = fig.add_subplot()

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
            self._set_info(self._draw(self._ax, self.key) or [""])
            self.refresh(now=True)

    # Dock pane page -------------------------------------------------------
    def set_shown(self, shown: bool) -> None:
        came_into_view = shown and not self._shown
        self._shown = shown
        if came_into_view:
            self._redraw()

    def can_close(self) -> bool:
        return True

    def build_qt(self):
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.backends.qt_compat import QtWidgets

        body = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(body)
        info = QtWidgets.QLabel("")
        info.setWordWrap(True)
        layout.addWidget(info)
        canvas = FigureCanvasQTAgg(self._ax.figure)
        canvas.setMinimumHeight(_CHART_HEIGHT // 2)
        canvas.setMaximumHeight(_CHART_HEIGHT)
        layout.addWidget(canvas, 1)
        layout.addStretch()                  # keeps the chart at the top
        self._set_info = lambda lines: info.setText(
            f"<b>{escape(lines[0])}</b><br><span style='color:{GREY}'>"
            + "<br>".join(escape(s) for s in lines[1:]) + "</span>")
        return body

    def build_tk(self, parent):
        import tkinter as tk

        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

        body = tk.Frame(parent, background=PANEL)
        info = tk.Label(body, text="", justify="left", anchor="w", wraplength=PANE_WIDTH - 24,
                        background=PANEL, foreground=GREY)
        info.pack(fill="x", padx=8, pady=(6, 0))
        FigureCanvasTkAgg(self._ax.figure, master=body).get_tk_widget().pack(side="top", fill="x")
        self._set_info = lambda lines: info.configure(text="\n".join(lines))
        return body
