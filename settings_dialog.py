"""
settings_dialog.py
------------------
Settings, opened by the plotter's settings (gear) button.  A click shows a
small menu under the button with two items, each opening its own modal
window:

  • Configuration… — edit config.yaml as text (comments and layout are
    kept).  Save checks it with config.parse_yaml_config and writes it only
    when it is valid; the app reads config.yaml at startup, so changes apply
    on the next start.
  • Test Profile… — read-only: pick a test and see its spool position over
    time: the live sweep's commanded profile and the replay of its sim CSV.
    Its window docks by its top-right corner to the main XY graph's
    top-right corner and stays there as the main window moves or resizes.

Qt is the app's normal backend; Tk is supported as a fallback.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, List, Tuple

import numpy as np
from matplotlib.axes import Axes
from matplotlib.figure import Figure

import config
from config import STROKE, TEST_SEQUENCE
from hardware import sim_replay_profile
from plotter import BLUE, GREEN, GREY, INK, PANEL, PLOT_BG, RED

_TITLE = "Settings"
_APPLY_NOTE = "Changes apply the next time the app starts."
_MENU_CONFIG = "Configuration…"
_MENU_PROFILE = "Test Profile…"
_PROFILE_SIZE = (560, 420)      # Test Profile window (px): sits over the main graph's top-right corner

# mode -> (time s, commanded spool position): HardwareInterface.sweep_profile
SweepProfile = Callable[[str], Tuple[np.ndarray, np.ndarray]]


def show_settings_menu(fig: Figure, anchor_ax: Axes, sweep_profile: SweepProfile,
                       plot_ax: Axes) -> None:
    """Show the settings menu under *anchor_ax* (the settings button) in
    *fig*'s window and open the window for the item picked.  *plot_ax* is
    the main XY graph, whose top-right corner the Test Profile window
    docks to."""
    window = _window(fig)
    canvas = fig.canvas
    # The button's bottom-left and bottom-right corners, in canvas pixels
    # from the top-left.
    bbox = anchor_ax.get_window_extent()
    x_px, right_px, y_px = bbox.x0, bbox.x1, fig.bbox.height - bbox.y0

    if _is_tk(window):
        import tkinter as tk

        widget = canvas.get_tk_widget()
        picked = []
        menu = tk.Menu(widget, tearoff=0)
        menu.add_command(label=_MENU_CONFIG, command=lambda: picked.append(_MENU_CONFIG))
        menu.add_command(label=_MENU_PROFILE, command=lambda: picked.append(_MENU_PROFILE))
        try:
            menu.tk_popup(widget.winfo_rootx() + int(x_px), widget.winfo_rooty() + int(y_px))
        finally:
            menu.grab_release()
        widget.update()                 # let the pick land before reading it
        choice = picked[0] if picked else None
    else:
        from matplotlib.backends.qt_compat import QtCore, QtWidgets

        ratio = getattr(canvas, "device_pixel_ratio", 1) or 1
        menu = QtWidgets.QMenu(canvas)
        menu.addAction(_MENU_CONFIG)
        menu.addAction(_MENU_PROFILE)
        # Right-aligned under the button: it sits at the window's right edge.
        left = right_px / ratio - menu.sizeHint().width()
        action = menu.exec(canvas.mapToGlobal(QtCore.QPoint(int(left), int(y_px / ratio))))
        choice = action.text() if action is not None else None

    if choice == _MENU_CONFIG:
        open_config_editor(fig)
    elif choice == _MENU_PROFILE:
        open_test_profile(fig, sweep_profile, plot_ax)


def open_config_editor(fig: Figure) -> bool:
    """Open the config.yaml editor as a modal window over *fig*'s window.
    Returns True if a new config.yaml was saved."""
    path = config.editable_config_path()
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else config.default_yaml_text()
    except OSError as exc:
        print(f"[Settings] cannot read {path}: {exc}")
        return False

    window = _window(fig)
    if _is_tk(window):
        return _TkEditor(window.winfo_toplevel(), path, text).run()
    return _qt_config_editor(window, path, text)


def open_test_profile(fig: Figure, sweep_profile: SweepProfile, plot_ax: Axes) -> None:
    """Open the Test Profile window (spool position vs. time) as a modal
    window docked to the top-right corner of *plot_ax*, the main XY graph."""
    window = _window(fig)
    if _is_tk(window):
        _tk_test_profile(window.winfo_toplevel(), sweep_profile, fig, plot_ax)
    else:
        _qt_test_profile(window, sweep_profile, fig, plot_ax)


def _window(fig: Figure):
    return getattr(getattr(fig.canvas, "manager", None), "window", None)


def _exec_docked_qt(dialog, parent) -> int:
    """Run Qt *dialog* modally, docked to *parent* (the main window): it
    opens where Qt places it, and when the main window moves it moves by
    the same amount, keeping its place relative to it.  Returns
    dialog.exec()'s result."""
    from matplotlib.backends.qt_compat import QtCore

    if parent is None:
        return dialog.exec()
    last = [parent.pos()]

    class Dock(QtCore.QObject):
        def eventFilter(self, obj, event):
            if event.type() == QtCore.QEvent.Type.Move:
                delta = parent.pos() - last[0]
                last[0] = parent.pos()
                if dialog.isVisible() and not delta.isNull():
                    dialog.move(dialog.pos() + delta)
            return False                 # never swallow the main window's events

    dock = Dock(dialog)
    parent.installEventFilter(dock)
    try:
        return dialog.exec()
    finally:
        parent.removeEventFilter(dock)


def _plot_top_right_px(fig: Figure, plot_ax: Axes) -> Tuple[float, float]:
    """*plot_ax*'s top-right corner in canvas pixels from the canvas's
    top-left (physical pixels, as matplotlib measures)."""
    bbox = plot_ax.get_window_extent()
    return bbox.x1, fig.bbox.height - bbox.y1


def _exec_corner_docked_qt(dialog, parent, fig: Figure, plot_ax: Axes) -> int:
    """Run Qt *dialog* modally, docked by its top-right corner to the
    top-right corner of *plot_ax* (the main XY graph): it opens there and
    goes back there whenever the main window moves, resizes, maximizes or
    restores.  Returns dialog.exec()'s result."""
    from matplotlib.backends.qt_compat import QtCore

    canvas = fig.canvas

    def place() -> None:
        if not canvas.isVisible():
            return
        ratio = getattr(canvas, "device_pixel_ratio", 1) or 1
        x_px, y_px = _plot_top_right_px(fig, plot_ax)
        corner = canvas.mapToGlobal(QtCore.QPoint(int(x_px / ratio), int(y_px / ratio)))
        dialog.move(corner.x() - dialog.frameGeometry().width(), corner.y())

    def place_later() -> None:
        # The canvas re-lays out the figure after its own resize event, so
        # measure the graph once that has happened.
        QtCore.QTimer.singleShot(0, place)

    class Dock(QtCore.QObject):
        def eventFilter(self, obj, event):
            kind = event.type()
            if kind == QtCore.QEvent.Type.Move:
                place()
            elif kind in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.WindowStateChange):
                place_later()
            return False                 # never swallow the main window's events

    place()                              # before showing: no flash elsewhere
    QtCore.QTimer.singleShot(0, place)   # again once shown, with its frame
    dock = Dock(dialog)
    watched = [w for w in (parent, canvas) if w is not None]
    for widget in watched:
        widget.installEventFilter(dock)
    try:
        return dialog.exec()
    finally:
        for widget in watched:
            widget.removeEventFilter(dock)


def _run_corner_docked_tk(win, root, fig: Figure, plot_ax: Axes) -> None:
    """Run Tk *win* modally until it closes, docked by its top-right corner
    to the top-right corner of *plot_ax* (the main XY graph)."""
    widget = fig.canvas.get_tk_widget()

    def place(_event=None) -> None:
        if not win.winfo_exists():
            return
        root.update_idletasks()
        x_px, y_px = _plot_top_right_px(fig, plot_ax)
        x = widget.winfo_rootx() + int(x_px) - win.winfo_width()
        y = widget.winfo_rooty() + int(y_px)
        win.geometry(f"+{x}+{y}")

    def follow(event) -> None:
        if event.widget is root or event.widget is widget:
            win.after_idle(place)        # after the canvas has re-laid out

    win.update_idletasks()
    place()
    bind_ids = [(w, w.bind("<Configure>", follow, add="+")) for w in (root, widget)]
    win.grab_set()                  # modal
    win.focus_set()
    try:
        win.wait_window()
    finally:
        for w, bind_id in bind_ids:
            w.unbind("<Configure>", bind_id)


def _run_docked_tk(win, root) -> None:
    """Run Tk *win* modally until it closes, docked to *root* (the main
    window): when the main window moves, *win* moves by the same amount,
    keeping its place relative to it."""
    root.update_idletasks()
    last = [root.winfo_rootx(), root.winfo_rooty()]

    def follow(event) -> None:
        if event.widget is not root or not win.winfo_exists():
            return
        x, y = root.winfo_rootx(), root.winfo_rooty()
        dx, dy = x - last[0], y - last[1]
        last[:] = [x, y]
        if dx or dy:
            win.geometry(f"+{win.winfo_x() + dx}+{win.winfo_y() + dy}")

    bind_id = root.bind("<Configure>", follow, add="+")
    win.grab_set()                  # modal
    win.focus_set()
    try:
        win.wait_window()
    finally:
        root.unbind("<Configure>", bind_id)


def _is_tk(window) -> bool:
    return window is not None and hasattr(window, "winfo_toplevel")


def _check(text: str) -> List[str]:
    """Problems in config YAML *text* (empty when it can be saved)."""
    if "\t" in text:
        return ["YAML does not allow tab characters: indent with spaces"]
    _values, errors = config.parse_yaml_config(text)
    return errors


def _save(path: Path, text: str) -> None:
    """Write *text* to *path* through a temporary file, so a failed write
    never leaves a half-written config.yaml."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ===========================================================================
# Test profile (shared by Qt and Tk)
# ===========================================================================
def _test_choices() -> List[Tuple[int, str]]:
    return [(tid, f"{cfg.label}  ·  {cfg.title}") for tid, cfg in TEST_SEQUENCE.items()]


def _describe(t: np.ndarray, x: np.ndarray) -> str:
    if len(x) == 0:
        return "no samples"
    return (f"{len(x)} points · {t[-1]:.2f} s · "
            f"spool {x.min():.3g} … {x.max():.3g} in")


def _draw_test_profile(ax: Axes, tid: int, sweep_profile: SweepProfile) -> List[str]:
    """Draw test *tid*'s spool position vs. time on *ax*; returns lines of
    description (plain text) for the window's info label."""
    cfg = TEST_SEQUENCE[tid]
    ax.clear()
    ax.set_facecolor(PLOT_BG)
    ax.axhline(0, color=GREY, linewidth=0.8)
    for sign in (1, -1):
        ax.axhline(sign * STROKE, color=GREY, linestyle="--", linewidth=1,
                   label="±Stroke (config)" if sign > 0 else None)

    lines = [f"ID {tid} · Mode {cfg.mode}"]
    try:
        t, x = sweep_profile(cfg.mode)
        ax.plot(t, x, color=BLUE, linewidth=1.8, label="Live sweep (commanded)")
        lines.append(f"Live sweep: {_describe(t, x)}")
    except Exception as exc:
        lines.append(f"Live sweep: not available ({exc})")
    try:
        t, x = sim_replay_profile(cfg.sim_file)
        ax.plot(t, x, color=GREEN, linewidth=1.5, marker="o", markersize=2.5,
                label="Sim replay (CSV)")
        lines.append(f"Sim replay ({cfg.sim_file}): {_describe(t, x)}")
    except OSError as exc:
        lines.append(f"Sim replay ({cfg.sim_file}): cannot load ({exc})")

    # An axhline right after clear() keeps the previous test's x data range,
    # so recompute the limits from what is drawn now.
    ax.relim()
    ax.autoscale_view()
    ax.set_title(cfg.title, fontsize=10, color=INK)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Spool Position (in)")
    ax.legend(loc="best", fontsize=8, frameon=False)
    return lines


# ===========================================================================
# Qt
# ===========================================================================
def _qt_test_profile(parent, sweep_profile: SweepProfile, main_fig: Figure, plot_ax: Axes) -> None:
    from html import escape

    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.backends.qt_compat import QtWidgets

    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle(f"{_TITLE} — Test Profile")
    dialog.setModal(True)
    dialog.resize(_PROFILE_SIZE[0], _PROFILE_SIZE[1])
    layout = QtWidgets.QVBoxLayout(dialog)

    row = QtWidgets.QHBoxLayout()
    row.addWidget(QtWidgets.QLabel("<b>Test</b>"))
    picker = QtWidgets.QComboBox()
    for tid, name in _test_choices():
        picker.addItem(name, tid)
    row.addWidget(picker, 1)
    layout.addLayout(row)

    info = QtWidgets.QLabel("")
    info.setWordWrap(True)
    layout.addWidget(info)

    fig = Figure(figsize=(5.4, 3.4), dpi=100, facecolor=PANEL)
    fig.subplots_adjust(left=0.12, right=0.97, top=0.91, bottom=0.14)
    ax = fig.add_subplot()
    canvas = FigureCanvasQTAgg(fig)
    layout.addWidget(canvas, 1)

    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    def show(_index: int = 0) -> None:
        lines = _draw_test_profile(ax, picker.currentData(), sweep_profile)
        info.setText(f"<b>{escape(lines[0])}</b><br><span style='color:{GREY}'>"
                     + "<br>".join(escape(s) for s in lines[1:]) + "</span>")
        canvas.draw_idle()

    picker.currentIndexChanged.connect(show)
    show()
    _exec_corner_docked_qt(dialog, parent, main_fig, plot_ax)


def _qt_config_editor(parent, path: Path, text: str) -> bool:
    from matplotlib.backends.qt_compat import QtCore, QtGui, QtWidgets

    class Highlighter(QtGui.QSyntaxHighlighter):
        """Comments grey, keys blue, scalars green."""
        _RULES = (
            (re.compile(r"^\s*[\w.-]+(?=\s*:)"), BLUE, True),
            (re.compile(r"(?<=:)\s*(true|false|[-+]?\d[\d.eE+-]*)\b", re.IGNORECASE), GREEN, False),
            (re.compile(r"(^|\s)#.*$"), GREY, False),
        )

        def __init__(self, document):
            super().__init__(document)
            self._formats = []
            for pattern, color, bold in self._RULES:
                fmt = QtGui.QTextCharFormat()
                fmt.setForeground(QtGui.QColor(color))
                if bold:
                    fmt.setFontWeight(QtGui.QFont.Weight.Bold)
                self._formats.append((pattern, fmt))

        def highlightBlock(self, block_text):
            for pattern, fmt in self._formats:
                for m in pattern.finditer(block_text):
                    self.setFormat(m.start(), m.end() - m.start(), fmt)

    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle(f"{_TITLE} — Configuration")
    dialog.setModal(True)
    dialog.resize(760, 640)
    layout = QtWidgets.QVBoxLayout(dialog)

    header = QtWidgets.QLabel(f"<b>{path}</b><br><span style='color:{GREY}'>{_APPLY_NOTE}</span>")
    header.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(header)

    editor = QtWidgets.QPlainTextEdit()
    font = QtGui.QFont("Consolas", 10)
    font.setStyleHint(QtGui.QFont.StyleHint.Monospace)   # another fixed-width font if Consolas is missing
    editor.setFont(font)
    editor.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
    editor.setTabChangesFocus(False)
    editor.setTabStopDistance(QtGui.QFontMetricsF(font).horizontalAdvance(" ") * 2)
    editor.setStyleSheet(f"QPlainTextEdit {{ background: {PLOT_BG}; color: {INK}; }}")
    editor.setPlainText(text)
    editor.document().setModified(False)
    dialog._highlighter = Highlighter(editor.document())   # keep the Python object alive
    layout.addWidget(editor, 1)

    errors_label = QtWidgets.QLabel("")
    errors_label.setStyleSheet(f"color: {RED};")
    errors_label.setWordWrap(True)
    errors_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(errors_label)

    buttons = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Save
        | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
    layout.addWidget(buttons)

    def on_save():
        new_text = editor.toPlainText()
        errors = _check(new_text)
        if errors:
            errors_label.setText("Not saved:\n" + "\n".join(f"• {e}" for e in errors))
            return
        try:
            _save(path, new_text)
        except OSError as exc:
            errors_label.setText(f"Not saved: {exc}")
            return
        print(f"[Settings] saved {path}")
        dialog.accept()

    def on_cancel():
        if editor.document().isModified():
            answer = QtWidgets.QMessageBox.question(
                dialog, _TITLE, "Discard your changes?",
                QtWidgets.QMessageBox.StandardButton.Discard
                | QtWidgets.QMessageBox.StandardButton.Cancel)
            if answer != QtWidgets.QMessageBox.StandardButton.Discard:
                return
        dialog.reject()

    buttons.accepted.connect(on_save)
    buttons.rejected.connect(on_cancel)
    saved = _exec_docked_qt(dialog, parent) == QtWidgets.QDialog.DialogCode.Accepted
    if saved:
        QtWidgets.QMessageBox.information(parent, _TITLE, f"Saved {path.name}.\n{_APPLY_NOTE}")
    return saved


# ===========================================================================
# Tk
# ===========================================================================
def _tk_test_profile(root, sweep_profile: SweepProfile, main_fig: Figure, plot_ax: Axes) -> None:
    import tkinter as tk
    from tkinter import ttk

    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

    win = tk.Toplevel(root)
    win.title(f"{_TITLE} — Test Profile")
    win.geometry(f"{_PROFILE_SIZE[0]}x{_PROFILE_SIZE[1]}")
    win.configure(background=PANEL)
    win.transient(root)

    choices = _test_choices()
    row = tk.Frame(win, background=PANEL)
    row.pack(fill="x", padx=8, pady=(8, 4))
    tk.Label(row, text="Test", background=PANEL, foreground=INK).pack(side="left")
    picker = ttk.Combobox(row, state="readonly", values=[name for _tid, name in choices])
    picker.pack(side="left", fill="x", expand=True, padx=6)
    info = tk.Label(win, text="", justify="left", anchor="w", background=PANEL, foreground=GREY)
    info.pack(fill="x", padx=8)

    fig = Figure(figsize=(5.4, 3.4), dpi=100, facecolor=PANEL)
    fig.subplots_adjust(left=0.12, right=0.97, top=0.91, bottom=0.14)
    ax = fig.add_subplot()
    canvas = FigureCanvasTkAgg(fig, master=win)
    canvas.get_tk_widget().pack(fill="both", expand=True, padx=8)
    tk.Button(win, text="Close", width=10, command=win.destroy).pack(side="right", padx=8, pady=8)

    def show(_event=None) -> None:
        tid = choices[picker.current()][0]
        info.configure(text="\n".join(_draw_test_profile(ax, tid, sweep_profile)))
        canvas.draw_idle()

    picker.bind("<<ComboboxSelected>>", show)
    picker.current(0)
    show()
    _run_corner_docked_tk(win, root, main_fig, plot_ax)


class _TkEditor:
    def __init__(self, root, path: Path, text: str):
        import tkinter as tk
        from tkinter import font as tkfont

        self._tk = tk
        self._root = root
        self._path = path
        self._saved = False
        self._original = text

        win = self._win = tk.Toplevel(root)
        win.title(f"{_TITLE} — Configuration")
        win.geometry("760x640")
        win.configure(background=PANEL)
        win.transient(root)
        win.protocol("WM_DELETE_WINDOW", self._on_cancel)

        tk.Label(win, text=f"{path}\n{_APPLY_NOTE}", justify="left", anchor="w",
                 background=PANEL, foreground=INK).pack(fill="x", padx=8, pady=(8, 4))

        frame = tk.Frame(win)
        frame.pack(fill="both", expand=True, padx=8)
        mono = tkfont.nametofont("TkFixedFont").copy()
        mono.configure(size=10)
        self._text = tk.Text(frame, wrap="none", undo=True, font=mono,
                             background=PLOT_BG, foreground=INK, tabs=(mono.measure("  "),))
        yscroll = tk.Scrollbar(frame, command=self._text.yview)
        self._text.configure(yscrollcommand=yscroll.set)
        yscroll.pack(side="right", fill="y")
        self._text.pack(side="left", fill="both", expand=True)
        self._text.insert("1.0", text)
        self._text.tag_configure("comment", foreground=GREY)

        self._errors = tk.Label(win, text="", justify="left", anchor="w",
                                foreground=RED, background=PANEL)
        self._errors.pack(fill="x", padx=8, pady=4)

        row = tk.Frame(win, background=PANEL)
        row.pack(fill="x", padx=8, pady=(0, 8))
        tk.Button(row, text="Cancel", width=10, command=self._on_cancel).pack(side="right")
        tk.Button(row, text="Save", width=10, command=self._on_save).pack(side="right", padx=6)

        self._highlight()
        self._text.bind("<KeyRelease>", lambda _e: self._highlight())

    def _highlight(self) -> None:
        self._text.tag_remove("comment", "1.0", "end")
        for i, line in enumerate(self._text.get("1.0", "end-1c").split("\n"), start=1):
            m = re.search(r"(^|\s)#.*$", line)
            if m:
                self._text.tag_add("comment", f"{i}.{m.start()}", f"{i}.end")

    def _current(self) -> str:
        return self._text.get("1.0", "end-1c")

    def _on_save(self) -> None:
        text = self._current()
        errors = _check(text)
        if not errors:
            try:
                _save(self._path, text)
            except OSError as exc:
                errors = [str(exc)]
        if errors:
            self._errors.configure(text="Not saved:\n" + "\n".join(f"• {e}" for e in errors))
            return
        print(f"[Settings] saved {self._path}")
        self._saved = True
        self._win.destroy()
        from tkinter import messagebox
        messagebox.showinfo(_TITLE, f"Saved {self._path.name}.\n{_APPLY_NOTE}", parent=self._root)

    def _on_cancel(self) -> None:
        if self._current() != self._original:
            from tkinter import messagebox
            if not messagebox.askyesno(_TITLE, "Discard your changes?", parent=self._win):
                return
        self._win.destroy()

    def run(self) -> bool:
        _run_docked_tk(self._win, self._root)
        return self._saved
