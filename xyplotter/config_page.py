"""
xyplotter/config_page.py
------------------------
ConfigPage — a dock pane page that edits a config.yaml as text (comments and
layout are kept).  Save runs the application's check and writes the file only
when it is valid; Revert goes back to the file.  Applications read their
config at startup, so changes apply on the next start.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, List

from .dock_pane import PANE_WIDTH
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

    def build_qt(self):
        from matplotlib.backends.qt_compat import QtGui, QtWidgets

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

        body = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(body)
        # Zero-width spaces let the long path wrap at its folders.
        header = QtWidgets.QLabel(re.sub(r"([\\/])", "\\1\u200b", str(self._path)))
        header.setWordWrap(True)
        layout.addWidget(header)

        editor = QtWidgets.QPlainTextEdit()
        font = QtGui.QFont("Consolas", 10)
        font.setStyleHint(QtGui.QFont.StyleHint.Monospace)   # another fixed-width font if Consolas is missing
        editor.setFont(font)
        editor.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        editor.setTabStopDistance(QtGui.QFontMetricsF(font).horizontalAdvance(" ") * 2)
        editor.setStyleSheet(f"QPlainTextEdit {{ background: {PLOT_BG}; color: {INK}; }}")
        self._highlighter = Highlighter(editor.document())   # keep the Python object alive
        layout.addWidget(editor, 1)

        message = QtWidgets.QLabel("")
        message.setWordWrap(True)
        layout.addWidget(message)

        row = QtWidgets.QHBoxLayout()
        row.addStretch()
        for text, action in (("Save", self._save), ("Revert", self._revert)):
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(lambda _checked=False, action=action: action())
            row.addWidget(button)
        layout.addLayout(row)

        def set_message(text: str, color: str) -> None:
            message.setStyleSheet(f"color: {color};")
            message.setText(text)

        def ask(question: str) -> bool:
            buttons = QtWidgets.QMessageBox.StandardButton
            return QtWidgets.QMessageBox.question(
                body, self.title, question, buttons.Discard | buttons.Cancel) == buttons.Discard

        self._get_text, self._set_text = editor.toPlainText, editor.setPlainText
        self._set_message, self._ask = set_message, ask
        set_message(_APPLY_NOTE, GREY)
        return body

    def build_tk(self, parent):
        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import messagebox

        body = tk.Frame(parent, background=PANEL)
        wrap = PANE_WIDTH - 24
        tk.Label(body, text=str(self._path), justify="left", anchor="w", wraplength=wrap,
                 background=PANEL, foreground=INK).pack(fill="x", padx=8, pady=(6, 4))

        # Bottom up, so the editor gets the space that is left.
        row = tk.Frame(body, background=PANEL)
        row.pack(side="bottom", fill="x", padx=8, pady=(0, 8))
        tk.Button(row, text="Revert", width=10, command=self._revert).pack(side="right")
        tk.Button(row, text="Save", width=10, command=self._save).pack(side="right", padx=6)
        message = tk.Label(body, text=_APPLY_NOTE, justify="left", anchor="w", wraplength=wrap,
                           foreground=GREY, background=PANEL)
        message.pack(side="bottom", fill="x", padx=8, pady=4)

        frame = tk.Frame(body)
        frame.pack(fill="both", expand=True, padx=8)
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
        self._set_message = lambda text, color: message.configure(text=text, foreground=color)
        self._ask = lambda question: messagebox.askyesno(self.title, question, parent=body)
        return body
