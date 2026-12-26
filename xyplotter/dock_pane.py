"""
xyplotter/dock_pane.py
----------------------
The dock pane at the main window's right, beside the graph: one tab per page
(e.g. a chart, the config editor), folded and unfolded by the plotter's arrow
button.

Unfolding widens the window by the pane's width, as far as its screen allows,
so the graph keeps its size; folding takes the pane's width off again (when
the window is maximized, once it is restored).  When the window is resized or
maximized, graph and pane grow in proportion.  Pages line their content up with
the main graph's plot area (Page.align), also while the window is resized.
The pane does not
block the main window: tests can run while it is open.  A folded pane keeps
its pages, so unsaved edits are still there when it unfolds.  Qt is the normal
backend; Tk is the fallback.
"""

from __future__ import annotations

import re
from typing import Callable, Optional, Protocol, Sequence, Tuple

from matplotlib.axes import Axes
from matplotlib.figure import Figure

from .window import BLUE, GREY, GRID, INK, PANEL, PANEL_2

PANE_WIDTH = 400            # least width (px)
_SHARE = 0.4 / 1.4          # the pane's share of the window's width: 400 px beside a 1000 px
                            # graph; in Qt, dragging the divider changes it


class Page(Protocol):
    """One tab of the pane.  It is built once, the first time the pane unfolds."""

    title: str

    def build_qt(self): ...                      # -> its QWidget
    def build_tk(self, parent): ...              # -> its Frame in *parent*
    def set_shown(self, shown: bool) -> None: ...    # it came into view / went out of view
    def can_close(self) -> bool: ...             # False keeps the main window open
    # Optional: line content up with the main graph's plot area.  *guide()*
    # gives its (top, bottom) in the main window's coordinates (px),
    # as it is now: keep it and call it whenever the page lays itself out.
    # def align(self, guide: Callable[[], Tuple[int, int]]) -> None: ...


class DockPane:
    """The pane of *fig*'s window, folded until toggle().  Pages line up with
    *guide_ax*, the main graph's axes, when given.  Use on the GUI thread."""

    def __init__(self, fig: Figure, pages: Sequence[Page], guide_ax: Optional[Axes] = None) -> None:
        self.is_open = False
        self._fig = fig
        self._guide_ax = guide_ax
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
            self._view = view(window, self._fig, self._pages, self._show_page, self._can_close,
                              self._guide_ax)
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


def _pane_width(window_width: int, share: float) -> int:
    return max(PANE_WIDTH, round(window_width * share))


def _beside(graph_width: int, share: float) -> int:
    """Width of a pane that has *share* of the window beside a graph this wide."""
    return max(PANE_WIDTH, round(graph_width * share / (1 - share)))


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
                 on_page: Callable[[int], None], can_close: Callable[[], bool],
                 guide_ax: Optional[Axes]) -> None:
        from matplotlib.backends.qt_compat import QtCore, QtWidgets

        self._window, self._fig = window, fig
        self._guide_ax = guide_ax
        self._aligned = [page for page in pages if hasattr(page, "align")]
        self._align_pending = False
        self._share = _SHARE
        self._pressed_width = 0                  # the dock's width when the divider was pressed
        self._fit_pending = False
        self._shrink_on_restore = 0              # px to take off when a maximized window is restored
        self._divider = window.style().pixelMetric(
            QtWidgets.QStyle.PixelMetric.PM_DockWidgetSeparatorExtent, None, window)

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
        tabs.currentChanged.connect(lambda _index: self._align_soon())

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

        view = self

        class WindowEvents(QtCore.QObject):
            def eventFilter(self, _obj, event):
                kind = event.type()
                if kind == QtCore.QEvent.Type.Resize:
                    view._align()
                    view._fit_soon()
                elif kind == QtCore.QEvent.Type.WindowStateChange:
                    QtCore.QTimer.singleShot(0, view._restored)
                    # Again once the maximize or restore has settled: a
                    # resizeDocks during it is sometimes lost.
                    QtCore.QTimer.singleShot(150, view._fit)
                # The window itself gets the mouse only on the divider.
                elif kind == QtCore.QEvent.Type.MouseButtonPress:
                    view._pressed_width = view._dock.width()
                elif kind == QtCore.QEvent.Type.MouseButtonRelease:
                    view._keep_dragged_share()
                elif kind == QtCore.QEvent.Type.Close and not can_close():
                    event.ignore()
                    return True
                return False

        self._events = WindowEvents(window)
        window.installEventFilter(self._events)

        class DockEvents(QtCore.QObject):
            def eventFilter(self, _obj, event):
                if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show):
                    view._align()
                    view._align_soon()
                return False

        self._dock_events = DockEvents(dock)
        dock.installEventFilter(self._dock_events)
        # At once, so the pane moves in step with the graph while the window
        # is dragged to a new size; and again once Qt has laid everything out.
        fig.canvas.mpl_connect("resize_event", lambda _event: (self._align(), self._align_soon()))

    def _resizable(self) -> bool:
        return not (self._window.isMaximized() or self._window.isFullScreen())

    def _fit_soon(self) -> None:
        """Fit the pane once Qt has laid the window out at its new size."""
        from matplotlib.backends.qt_compat import QtCore

        if not self._fit_pending:
            self._fit_pending = True
            QtCore.QTimer.singleShot(0, self._fit)

    def _keep_dragged_share(self) -> None:
        width = self._dock.width()
        if self._dock.isVisible() and width != self._pressed_width:
            self._share = width / (self._window.width() - self._divider)

    def _fit(self) -> None:
        """Give the pane its share of the window's width."""
        from matplotlib.backends.qt_compat import QtCore

        self._fit_pending = False
        if self._dock.isVisible():
            width = _pane_width(self._window.width() - self._divider, self._share)
            self._window.resizeDocks([self._dock], [width], QtCore.Qt.Orientation.Horizontal)
        self._align_soon()

    def _align_soon(self) -> None:
        """Line the pages up once Qt has laid the window out."""
        from matplotlib.backends.qt_compat import QtCore

        if self._aligned and self._guide_ax is not None and not self._align_pending:
            self._align_pending = True
            QtCore.QTimer.singleShot(0, self._align)

    def _guide(self) -> Tuple[int, int]:
        """The main graph's plot area, (top, bottom) in the window's
        coordinates, as it is now.  From the canvas widget's own geometry,
        which Qt updates before any resize event is handled, so it is right
        whichever widget hears of a resize first."""
        from matplotlib.backends.qt_compat import QtCore

        canvas = self._fig.canvas
        box = self._guide_ax.get_position()               # figure fractions, from the bottom
        origin = canvas.mapTo(self._window, QtCore.QPoint(0, 0)).y()
        return (origin + round((1 - box.y1) * canvas.height()),
                origin + round((1 - box.y0) * canvas.height()))

    def _align(self) -> None:
        """Have the pages line up with the main graph's plot area now."""
        self._align_pending = False
        if self._guide_ax is None or not self._dock.isVisible():
            return
        for page in self._aligned:
            page.align(self._guide)

    def unfold(self) -> None:
        window = self._window
        self._shrink_on_restore = 0
        if self._resizable():
            screen = window.screen().availableGeometry()
            frame, client = window.frameGeometry(), window.geometry()
            x, width = _widened(frame.x(), frame.width(), screen.left(), screen.right() + 1,
                                _beside(window.width(), self._share) + self._divider)
            if width > frame.width():
                # Move and widen in one step: widened first, the window can
                # hang past the screen's edge and Windows moves it to
                # another screen.
                window.setGeometry(x + client.x() - frame.x(), client.y(),
                                   client.width() + width - frame.width(), client.height())
        self._dock.show()
        self._fit()

    def fold(self) -> None:
        """Hide the pane and take its width off the window, so the graph
        keeps its size; a maximized window loses it when it is restored."""
        from matplotlib.backends.qt_compat import QtCore

        pane = self._dock.width() + self._divider
        self._dock.hide()
        if self._resizable():
            # Once Qt has taken the pane out of the window's minimum size,
            # which still holds it until the next layout pass.
            width = self._window.width() - pane
            QtCore.QTimer.singleShot(0, lambda: self._window.resize(width, self._window.height()))
        else:
            self._shrink_on_restore = pane

    def _restored(self) -> None:
        """The window left maximized: if the pane was folded meanwhile, the
        restored size still has room for it, so take that off."""
        if self._shrink_on_restore and self._resizable() and not self._dock.isVisible():
            self._window.resize(self._window.width() - self._shrink_on_restore, self._window.height())
            self._shrink_on_restore = 0

    def focus_graph(self) -> None:
        self._fig.canvas.setFocus()


# ===========================================================================
# Tk
# ===========================================================================
class _TkView:
    def __init__(self, window, fig: Figure, pages: Sequence[Page],
                 on_page: Callable[[int], None], can_close: Callable[[], bool],
                 guide_ax: Optional[Axes] = None) -> None:
        import tkinter as tk
        from tkinter import ttk

        root = self._root = window.winfo_toplevel()
        self._graph = fig.canvas.get_tk_widget()
        self._shrink_on_restore = 0              # px to take off when a zoomed window is restored
        self._guide_ax = guide_ax
        self._aligned = [page for page in pages if hasattr(page, "align")]
        self._align_pending = False

        frame = self._frame = tk.Frame(root, background=PANEL, width=PANE_WIDTH)
        frame.is_dock_pane = True
        frame.pack_propagate(False)              # keep the width whatever the pages ask for
        tabs = ttk.Notebook(frame)
        for page in pages:
            tabs.add(page.build_tk(tabs), text=page.title)
        tabs.pack(fill="both", expand=True)
        tabs.bind("<<NotebookTabChanged>>", lambda _event: (on_page(tabs.index("current")),
                                                           self._align_soon()))

        root.bind("<Configure>", self._on_configure, add="+")
        # At once, so the pane moves in step with the graph; and again once
        # Tk has laid everything out.
        fig.canvas.mpl_connect("resize_event", lambda _event: (self._align(), self._align_soon()))
        manager = fig.canvas.manager
        root.protocol("WM_DELETE_WINDOW", lambda: can_close() and _close_figure(manager))

    def _geometry(self) -> Tuple[int, int, int, int]:
        """(width, height, x, y), as Tk's geometry() takes them back."""
        self._root.update_idletasks()
        return tuple(int(v) for v in
                     re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", self._root.geometry()).groups())

    def _resizable(self) -> bool:
        return self._root.state() == "normal"

    def _on_configure(self, event) -> None:
        """The window was resized: give the pane its share of the width."""
        if event.widget is self._root:
            self._frame.configure(width=_pane_width(event.width, _SHARE))
            if self._shrink_on_restore and self._resizable():
                self._root.after_idle(self._restored)
        self._align_soon()

    def _restored(self) -> None:
        """The window left zoomed: if the pane was folded meanwhile, the
        restored size still has room for it, so take that off."""
        if self._shrink_on_restore and self._resizable() and not self._frame.winfo_ismapped():
            w, h, x, y = self._geometry()
            self._root.geometry(f"{max(1, w - self._shrink_on_restore)}x{h}+{x}+{y}")
        self._shrink_on_restore = 0

    def _guide(self) -> Tuple[int, int]:
        """The main graph's plot area, (top, bottom) in the window's
        coordinates (px), from the canvas widget's geometry as it is now."""
        graph = self._graph
        box = self._guide_ax.get_position()               # figure fractions, from the bottom
        origin = graph.winfo_rooty() - self._root.winfo_rooty()
        height = graph.winfo_height()
        return origin + round((1 - box.y1) * height), origin + round((1 - box.y0) * height)

    def _align_soon(self) -> None:
        if self._aligned and self._guide_ax is not None and not self._align_pending:
            self._align_pending = True
            self._root.after_idle(self._align)

    def _align(self) -> None:
        """Have the pages line up with the main graph's plot area now."""
        self._align_pending = False
        if self._guide_ax is None or not self._frame.winfo_ismapped():
            return
        for page in self._aligned:
            page.align(self._guide)

    def unfold(self) -> None:
        self._shrink_on_restore = 0
        if self._resizable():
            w, h, x, y = self._geometry()
            left, right = _tk_screen_span(self._root)
            new_x, new_w = _widened(x, w, left, right, _beside(w, _SHARE))
            if new_w > w:
                self._root.geometry(f"{new_w}x{h}+{new_x}+{y}")
        self._frame.pack(side="right", fill="y", before=self._graph)
        self._set_min_width(PANE_WIDTH)
        self._align_soon()

    def _set_min_width(self, pane: int) -> None:
        """The window's least size: the graph's (set at startup, see
        window._keep_min_size) plus *pane* px for the unfolded pane."""
        root = self._root
        root.pane_min_width = pane
        base = getattr(root, "base_min_size", None)
        if base is not None:
            root.minsize(base[0] + pane, base[1])

    def fold(self) -> None:
        """Hide the pane and take its width off the window, so the graph
        keeps its size; a zoomed window loses it when it is restored."""
        pane = self._frame.winfo_width()
        self._set_min_width(0)                   # else the minimum keeps the pane's room
        # Resize first: the graph is then drawn once, at its final width.
        if self._resizable():
            w, h, x, y = self._geometry()
            self._root.geometry(f"{max(1, w - pane)}x{h}+{x}+{y}")
        else:
            self._shrink_on_restore = pane
        self._frame.pack_forget()
        self._set_min_width(0)

    def focus_graph(self) -> None:
        self._graph.focus_set()


def _tk_screen_span(root) -> Tuple[int, int]:
    """(left, right) of the work area of the monitor *root* is on.  Tk only
    knows the primary screen, so on Windows ask the system."""
    try:
        import ctypes
        from ctypes import wintypes

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        user32 = ctypes.windll.user32
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()   # the frame, not Tk's client window
        info = MonitorInfo(cbSize=ctypes.sizeof(MonitorInfo))
        if user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info)):
            return info.rcWork.left, info.rcWork.right
    except (AttributeError, OSError):            # not Windows
        pass
    return 0, root.winfo_screenwidth()


def _close_figure(manager) -> None:
    from matplotlib._pylab_helpers import Gcf

    Gcf.destroy(manager)                         # what matplotlib's own close button does
