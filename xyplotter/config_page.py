"""
xyplotter/config_page.py
------------------------
ConfigPage — a dock pane page that edits a config.yaml as text (comments and
layout are kept).  Save runs the application's check and writes the file only
when it is valid; Revert goes back to the file.  Applications read their
config at startup, so changes apply on the next start.  The editor's top and
bottom line up with the main graph's plot area (align).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .window import BLUE, GREEN, GREY, INK, PANEL, PLOT_BG, RED

_APPLY_NOTE = "Changes apply the next time the app starts."
_MAX_PROBLEMS = 6           # problems listed at once, so the editor keeps its space

ConfigCheck = Callable[[str], List[str]]           # YAML text -> problems ([] = can be saved)


class ConfigPage:
    """Editor for the config file *path* (*default_text* when it doesn't exist
    yet).  *check* lists the problems in edited text; only text with none is saved."""

    title = "Configuration"

    def __init__(self, path: Path, check: ConfigCheck, default_text: str = "") -> None:
        self._path = Path(path)
        self._check = check
        self._default_text = default_text
        self._file_text = ""                 # the text as last loaded or saved
        # Set by build_qt / build_tk:
        self._get_text: Callable[[], str]
        self._set_text: Callable[[str], None]
        self._set_message: Callable[[str, str], None]    # (text, color)
        self._ask: Callable[[str], bool]                 # yes/no question
        self._place: Callable[[], None] = lambda: None
        self._guide: Optional[Callable[[], Tuple[int, int]]] = None   # main plot area's (top, bottom), window px

    @property
    def is_modified(self) -> bool:
        return self._get_text() != self._file_text

    def _load(self) -> None:
        """Show the file's current text."""
        try:
            text = self._path.read_text(encoding="utf-8") if self._path.is_file() else self._default_text
        except (OSError, UnicodeDecodeError) as exc:
            self._set_message(f"Cannot read {self._path.name}: {exc}", RED)
            return
        if text != self._get_text():
            self._set_text(text)
        self._file_text = self._get_text()   # as the editor returns it

    def _save(self) -> None:
        text = self._get_text()
        # YAML does not allow tabs; say so plainly instead of the parser's message.
        problems = (["YAML does not allow tab characters: indent with spaces"] if "\t" in text
                    else self._check(text))
        if not problems:
            # Through a temporary file, so a failed write never leaves a
            # half-written config.yaml.
            tmp = self._path.with_name(self._path.name + ".tmp")
            try:
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, self._path)
            except OSError as exc:
                problems = [str(exc)]
        if problems:
            lines = [f"• {p}" for p in problems[:_MAX_PROBLEMS]]
            if len(problems) > _MAX_PROBLEMS:
                lines.append(f"… and {len(problems) - _MAX_PROBLEMS} more")
            self._set_message("Not saved:\n" + "\n".join(lines), RED)
            return
        self._file_text = text
        self._set_message(f"Saved. {_APPLY_NOTE}", GREEN)
        print(f"[Settings] saved {self._path}")

    def _revert(self) -> None:
        if not self.is_modified or self._ask("Discard your changes?"):
            self._set_message(_APPLY_NOTE, GREY)
            self._load()

    # Dock pane page -------------------------------------------------------
    def set_shown(self, shown: bool) -> None:
        if shown and not self.is_modified:
            self._load()                     # it may have been edited elsewhere

    def can_close(self) -> bool:
        return not self.is_modified or self._ask(
            f"{self._path.name} has unsaved changes. Discard them and close?")

    def align(self, guide: Callable[[], Tuple[int, int]]) -> None:
        self._guide = guide
        self._place()

    def build_qt(self):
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

        page = self

        class Body(QtWidgets.QWidget):
            """Lays its widgets out itself (place), on every resize."""
            def resizeEvent(self, event):
                super().resizeEvent(event)
                place()

        body = Body()
        body.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)   # the pane's light background
        body.setMinimumHeight(220)
        # One line, so the editor can start level with the main graph; the
        # full path is its tooltip.
        header = QtWidgets.QLabel(self._path.name, body)
        header.setToolTip(str(self._path))

        editor = QtWidgets.QPlainTextEdit(body)
        font = QtGui.QFont("Consolas", 10)
        font.setStyleHint(QtGui.QFont.StyleHint.Monospace)   # another fixed-width font if Consolas is missing
        editor.setFont(font)
        editor.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        editor.setTabStopDistance(QtGui.QFontMetricsF(font).horizontalAdvance(" ") * 2)
        editor.setStyleSheet(f"QPlainTextEdit {{ background: {PLOT_BG}; color: {INK}; }}")
        self._highlighter = Highlighter(editor.document())   # keep the Python object alive

        # The message beside the buttons, so both fit under the editor in the
        # room the main graph leaves under its plot area.
        message = QtWidgets.QLabel("", body)
        message.setWordWrap(True)
        buttons = []
        for text, action in (("Save", self._save), ("Revert", self._revert)):
            button = QtWidgets.QPushButton(text, body)
            button.clicked.connect(lambda _checked=False, action=action: action())
            buttons.append(button)

        def place() -> None:
            """Editor from the main graph's plot area's top to its bottom
            (or as much of that as the header and the row below leave);
            header above it, message and buttons below."""
            side, gap = 8, 4
            w, h = body.width(), body.height()
            header_h = header.sizeHint().height()
            button_w = max(b.sizeHint().width() for b in buttons)
            button_h = max(b.sizeHint().height() for b in buttons)
            message_w = max(50, w - 2 * side - len(buttons) * (button_w + gap))
            row_h = max(button_h, message.heightForWidth(message_w))
            top, bottom = header_h + 2, h - gap - row_h - gap          # the editor's room
            if page._guide is not None:
                origin = body.mapTo(body.window(), QtCore.QPoint(0, 0)).y()
                guide_top, guide_bottom = (y - origin for y in page._guide())
                if guide_bottom - guide_top >= 60:
                    top, bottom = max(top, guide_top), min(bottom, guide_bottom)
            header.setGeometry(side, max(0, top - 2 - header_h), w - 2 * side, header_h)
            editor.setGeometry(side, top, w - 2 * side, max(40, bottom - top))
            row_top = editor.geometry().bottom() + 1 + gap
            message.setGeometry(side, row_top, message_w, row_h)
            x = w - side - len(buttons) * (button_w + gap) + gap
            for button in buttons:
                button.setGeometry(x, row_top + row_h - button_h, button_w, button_h)
                x += button_w + gap

        def set_message(text: str, color: str) -> None:
            message.setStyleSheet(f"color: {color};")
            message.setText(text)
            place()                                  # a longer message takes room from the editor

        def ask(question: str) -> bool:
            buttons = QtWidgets.QMessageBox.StandardButton
            return QtWidgets.QMessageBox.question(
                body, self.title, question, buttons.Discard | buttons.Cancel) == buttons.Discard

        self._get_text, self._set_text = editor.toPlainText, editor.setPlainText
        self._set_message, self._ask = set_message, ask
        self._place = place
        set_message(_APPLY_NOTE, GREY)
        return body

    def build_tk(self, parent):
        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import messagebox

        body = tk.Frame(parent, background=PANEL)
        header = tk.Label(body, text=self._path.name, anchor="w", background=PANEL, foreground=INK)
        row = tk.Frame(body, background=PANEL)
        tk.Button(row, text="Revert", width=10, command=self._revert).pack(side="right")
        tk.Button(row, text="Save", width=10, command=self._save).pack(side="right", padx=6)
        message = tk.Label(row, text=_APPLY_NOTE, justify="left", anchor="w",
                           foreground=GREY, background=PANEL)
        message.pack(side="left", fill="x", expand=True)

        frame = tk.Frame(body)
        mono = self._font = tkfont.nametofont("TkFixedFont").copy()
        mono.configure(size=10)
        editor = tk.Text(frame, wrap="none", undo=True, font=mono, width=1, height=1,
                         background=PLOT_BG, foreground=INK, tabs=(mono.measure("  "),))
        yscroll = tk.Scrollbar(frame, command=editor.yview)
        xscroll = tk.Scrollbar(frame, orient="horizontal", command=editor.xview)
        editor.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        yscroll.pack(side="right", fill="y")
        xscroll.pack(side="bottom", fill="x")
        editor.pack(side="left", fill="both", expand=True)

        def place(_event=None) -> None:
            """Editor (with its scroll bars) from the main graph's plot
            area's top to its bottom, or as much of that as the header and
            the row below leave; header above it, message and buttons below."""
            side, gap = 8, 4
            w, h = body.winfo_width(), body.winfo_height()
            if w < 50 or h < 50:                 # not laid out yet
                return
            message.configure(wraplength=max(50, w - 2 * side - 200))
            header_h, row_h = header.winfo_reqheight(), row.winfo_reqheight()
            top, bottom = header_h + 2, h - gap - row_h - gap      # the editor's room
            if self._guide is not None:
                origin = body.winfo_rooty() - body.winfo_toplevel().winfo_rooty()
                guide_top, guide_bottom = (y - origin for y in self._guide())
                if guide_bottom - guide_top >= 60:
                    top, bottom = max(top, guide_top), min(bottom, guide_bottom)
            bottom = max(bottom, top + 40)
            header.place(x=side, y=max(0, top - 2 - header_h), width=w - 2 * side, height=header_h)
            frame.place(x=side, y=top, width=w - 2 * side, height=bottom - top)
            row.place(x=side, y=bottom + gap, width=w - 2 * side, height=row_h)

        body.bind("<Configure>", place, add="+")
        self._place = place
        editor.tag_configure("comment", foreground=GREY)

        def get_text() -> str:
            return editor.get("1.0", "end-1c")

        def highlight(_event=None) -> None:
            editor.tag_remove("comment", "1.0", "end")
            for i, line in enumerate(get_text().split("\n"), start=1):
                m = re.search(r"(^|\s)#.*$", line)
                if m:
                    editor.tag_add("comment", f"{i}.{m.start()}", f"{i}.end")

        def set_text(text: str) -> None:
            editor.delete("1.0", "end")
            editor.insert("1.0", text)
            editor.edit_reset()              # undo must not go back past the file's text
            highlight()

        editor.bind("<KeyRelease>", highlight)
        self._get_text, self._set_text = get_text, set_text
        def set_message(text: str, color: str) -> None:
            message.configure(text=text, foreground=color)
            body.after_idle(place)               # a longer message takes room from the editor

        self._set_message = set_message
        self._ask = lambda question: messagebox.askyesno(self.title, question, parent=body)
        return body
