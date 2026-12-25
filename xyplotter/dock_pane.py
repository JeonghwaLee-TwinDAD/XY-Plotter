"""
xyplotter/dock_pane.py
----------------------
The dock pane at the main window's right, beside the graph: one tab per page
(e.g. a chart, the config editor), folded and unfolded by the plotter's arrow
button.

Unfolding widens the window by the pane's width, as far as the screen allows,
so the graph keeps its size; folding gives the width back.  The pane does not
block the main window: tests can run while it is open.  A folded pane keeps
its pages, so unsaved edits are still there when it unfolds.  Qt is the normal
backend; Tk is the fallback.
"""

from __future__ import annotations

import re
from typing import Callable, Protocol, Sequence, Tuple

from matplotlib.figure import Figure

from .window import BLUE, GREY, GRID, INK, PANEL, PANEL_2

PANE_WIDTH = 400            # px; in Qt the divider can be dragged to widen it


class Page(Protocol):
    """One tab of the pane.  It is built once, the first time the pane unfolds."""

    title: str

    def build_qt(self): ...                      # -> its QWidget
    def build_tk(self, parent): ...              # -> its Frame in *parent*
    def set_shown(self, shown: bool) -> None: ...    # it came into view / went out of view
    def can_close(self) -> bool: ...             # False keeps the main window open


class DockPane:
    """The pane of *fig*'s window, folded until toggle().  Use on the GUI thread."""

    def __init__(self, fig: Figure, pages: Sequence[Page]) -> None:
        self.is_open = False
        self._fig = fig
        self._pages = tuple(pages)
        self._current = 0                        # index of the tab in front
        self._view = None                        # the toolkit's widgets, once built

    def toggle(self) -> None:
        """Unfold the pane, or fold it."""
        window = getattr(getattr(self._fig.canvas, "manager", None), "window", None)
        if window is None:
            return
        if self._view is None:
            view = _TkView if hasattr(window, "winfo_toplevel") else _QtView
            self._view = view(window, self._fig, self._pages, self._show_page, self._can_close)
        self.is_open = not self.is_open
        if self.is_open:
            self._view.unfold()
        else:
            self._view.fold()
        self._show_page(self._current)

    def _show_page(self, index: int) -> None:
        self._current = index
        for i, page in enumerate(self._pages):
            page.set_shown(self.is_open and i == index)
        self._view.focus_graph()                 # keep the main window's shortcuts (F8) working

    def _can_close(self) -> bool:
        return all(page.can_close() for page in self._pages)


def _widened(x: int, width: int, screen_left: int, screen_right: int, room: int) -> Tuple[int, int]:
    """(new x, new width) of a window made up to *room* px wider without
    leaving the screen; it moves left when its right side has no space."""
    new_width = max(width, min(width + room, screen_right - screen_left))
    return max(screen_left, min(x, screen_right - new_width)) if new_width > width else x, new_width


# ===========================================================================
# Qt
# ===========================================================================
class _QtView:
    def __init__(self, window, fig: Figure, pages: Sequence[Page],
                 on_page: Callable[[int], None], can_close: Callable[[], bool]) -> None:
        from matplotlib.backends.qt_compat import QtCore, QtWidgets

        self._window, self._fig = window, fig
        self._width = PANE_WIDTH
        self._added = 0                          # px the window was widened by

        tabs = QtWidgets.QTabWidget()
        tabs.setMinimumWidth(PANE_WIDTH)
        # The graph's light colors, also when Windows uses a dark theme.
        tabs.setObjectName("dock_pane")
        tabs.setStyleSheet(
            f"#dock_pane, #dock_pane > QStackedWidget > QWidget {{ background: {PANEL}; }} "
            f"#dock_pane::pane {{ border: 1px solid {GRID}; }} QLabel {{ color: {INK}; }} "
            f"QTabBar::tab {{ background: {PANEL_2}; color: {INK}; padding: 6px 14px; "
            f"border-bottom: 2px solid {GRID}; }} "
            f"QTabBar::tab:selected {{ background: {PANEL}; border-bottom: 2px solid {BLUE}; }} "
            f"QPushButton {{ background: {PANEL_2}; color: {INK}; border: 1px solid {GREY}; "
            f"padding: 4px 16px; }} QPushButton:pressed {{ background: {GRID}; }}")
        for page in pages:
            tabs.addTab(page.build_qt(), page.title)
        tabs.currentChanged.connect(on_page)

        dock = self._dock = QtWidgets.QDockWidget(window)
        dock.setObjectName("dock_pane_dock")
        dock.setAllowedAreas(QtCore.Qt.DockWidgetArea.RightDockWidgetArea)
        # No title bar or ×: the arrow button is what folds it.
        dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        dock.setTitleBarWidget(QtWidgets.QWidget())
        dock.setWidget(tabs)
        dock.hide()
        window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.hide()

        class CloseGuard(QtCore.QObject):
            def eventFilter(self, _obj, event):
                if event.type() == QtCore.QEvent.Type.Close and not can_close():
                    event.ignore()
                    return True
                return False

        self._guard = CloseGuard(window)
        window.installEventFilter(self._guard)

    def _resizable(self) -> bool:
        return not (self._window.isMaximized() or self._window.isFullScreen())

    def unfold(self) -> None:
        from matplotlib.backends.qt_compat import QtCore, QtWidgets

        window = self._window
        self._added = 0
        if self._resizable():
            screen = window.screen().availableGeometry()
            frame = window.frameGeometry()
            border = frame.width() - window.width()
            divider = window.style().pixelMetric(
                QtWidgets.QStyle.PixelMetric.PM_DockWidgetSeparatorExtent, None, window)
            x, width = _widened(frame.x(), frame.width(), screen.left(), screen.right() + 1,
                                self._width + divider)
            self._added = width - frame.width()
            if self._added:
                window.resize(width - border, window.height())
                window.move(x, frame.y())
        self._dock.show()
        window.resizeDocks([self._dock], [self._width], QtCore.Qt.Orientation.Horizontal)

    def fold(self) -> None:
        self._width = self._dock.width()         # as dragged, for the next time
        self._dock.hide()
        if self._added and self._resizable():
            self._window.resize(self._window.width() - self._added, self._window.height())

    def focus_graph(self) -> None:
        self._fig.canvas.setFocus()


# ===========================================================================
# Tk
# ===========================================================================
class _TkView:
    def __init__(self, window, fig: Figure, pages: Sequence[Page],
                 on_page: Callable[[int], None], can_close: Callable[[], bool]) -> None:
        import tkinter as tk
        from tkinter import ttk

        root = self._root = window.winfo_toplevel()
        self._graph = fig.canvas.get_tk_widget()
        self._added = 0                          # px the window was widened by

        frame = self._frame = tk.Frame(root, background=PANEL, width=PANE_WIDTH)
        frame.is_dock_pane = True
        frame.pack_propagate(False)              # keep the width whatever the pages ask for
        tabs = ttk.Notebook(frame)
        for page in pages:
            tabs.add(page.build_tk(tabs), text=page.title)
        tabs.pack(fill="both", expand=True)
        tabs.bind("<<NotebookTabChanged>>", lambda _event: on_page(tabs.index("current")))

        manager = fig.canvas.manager
        root.protocol("WM_DELETE_WINDOW", lambda: can_close() and _close_figure(manager))

    def _geometry(self) -> Tuple[int, int, int, int]:
        """(width, height, x, y), as Tk's geometry() takes them back."""
        self._root.update_idletasks()
        return tuple(int(v) for v in
                     re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", self._root.geometry()).groups())

    def _resizable(self) -> bool:
        return self._root.state() == "normal"

    def unfold(self) -> None:
        self._added = 0
        if self._resizable():
            w, h, x, y = self._geometry()
            new_x, new_w = _widened(x, w, 0, self._root.winfo_screenwidth(), PANE_WIDTH)
            self._added = new_w - w
            if self._added:
                self._root.geometry(f"{new_w}x{h}+{new_x}+{y}")
        self._frame.pack(side="right", fill="y", before=self._graph)

    def fold(self) -> None:
        # Resize first: the graph is then drawn once, at its final width.
        if self._added and self._resizable():
            w, h, x, y = self._geometry()
            self._root.geometry(f"{w - self._added}x{h}+{x}+{y}")
        self._frame.pack_forget()

    def focus_graph(self) -> None:
        self._graph.focus_set()


def _close_figure(manager) -> None:
    from matplotlib._pylab_helpers import Gcf

    Gcf.destroy(manager)                         # what matplotlib's own close button does
