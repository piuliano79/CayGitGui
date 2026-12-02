# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Read-only diff viewer with colored lines and per-hunk actions."""
from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import QPlainTextEdit

from ..git.diff import hunk_at_line
from ..i18n import _
from .common import mono_font


def _fmt(fg: str | None = None, bg: str | None = None, bold: bool = False) -> QTextCharFormat:
    f = QTextCharFormat()
    if fg:
        f.setForeground(QColor(fg))
    if bg:
        f.setBackground(QColor(bg))
    if bold:
        f.setFontWeight(700)
    return f


class DiffHighlighter(QSyntaxHighlighter):
    ADD = _fmt("#1a5e20", "#dcf5dc")
    DEL = _fmt("#8b1a1a", "#fbe0e0")
    HUNK = _fmt("#3a5a9a", "#e8eefb")
    META = _fmt("#555555", bold=True)

    def highlightBlock(self, text: str) -> None:  # noqa: N802 - Qt API
        if text.startswith(("+++", "---", "diff ", "index ", "new file", "deleted file",
                            "similarity", "rename ", "old mode", "new mode")):
            self.setFormat(0, len(text), self.META)
        elif text.startswith("+"):
            self.setFormat(0, len(text), self.ADD)
        elif text.startswith("-"):
            self.setFormat(0, len(text), self.DEL)
        elif text.startswith("@@"):
            self.setFormat(0, len(text), self.HUNK)


class DiffView(QPlainTextEdit):
    """Shows a diff. ``mode`` sets which hunk actions the context menu offers:
    "unstaged" (stage / discard), "staged" (unstage) or "" (none)."""

    hunk_action = pyqtSignal(str, int)  # action ("stage"/"unstage"/"discard"), hunk index

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFont(mono_font())
        self._hl = DiffHighlighter(self.document())
        self.mode = ""
        self._diff = ""
        self.setPlaceholderText(_("Select a file to see its changes"))

    def set_diff(self, diff: str, mode: str = "") -> None:
        self._diff = diff
        self.mode = mode
        if diff and "\0" in diff[:8000]:
            self.setPlainText(_("Binary file"))
            return
        if len(diff) > 2_000_000:
            diff = diff[:2_000_000] + "\n… " + _("diff truncated (too large)")
        self.setPlainText(diff.rstrip("\n"))

    def clear_diff(self) -> None:
        self.set_diff("")

    def contextMenuEvent(self, event):  # noqa: N802 - Qt API
        menu = self.createStandardContextMenu()
        cursor = self.cursorForPosition(event.pos())
        idx = hunk_at_line(self._diff, cursor.blockNumber()) if self.mode else None
        if idx is not None:
            menu.addSeparator()
            if self.mode == "unstaged":
                menu.addAction(_("Stage this hunk"),
                               lambda: self.hunk_action.emit("stage", idx))
                menu.addAction(_("Discard this hunk…"),
                               lambda: self.hunk_action.emit("discard", idx))
            elif self.mode == "staged":
                menu.addAction(_("Unstage this hunk"),
                               lambda: self.hunk_action.emit("unstage", idx))
        menu.exec(event.globalPos())

    def scroll_to_top(self) -> None:
        self.moveCursor(QTextCursor.MoveOperation.Start)
        self.ensureCursorVisible()

