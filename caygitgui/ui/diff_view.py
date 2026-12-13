# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Read-only diff viewer with colored lines and per-hunk actions."""
from __future__ import annotations

from PyQt6.QtCore import QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import QPlainTextEdit, QWidget

from ..git.diff import DiffLine, hunk_at_line, number_lines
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
    HUNK_TITLE = _fmt("#3a5a9a", "#e8eefb", bold=True)

    numbers: list[DiffLine] = []

    def highlightBlock(self, text: str) -> None:  # noqa: N802 - Qt API
        n = self.currentBlock().blockNumber()
        line = self.numbers[n] if n < len(self.numbers) else None
        if line is not None and line.hunk is not None:
            self.setFormat(0, len(text), self.HUNK_TITLE)
        elif line is not None and (line.old is None) != (line.new is None):
            # Inside a hunk: decide by the numbers, so a removed "--x" line is not a header.
            self.setFormat(0, len(text), self.ADD if line.old is None else self.DEL)
        elif text.startswith(("+++", "---", "diff ", "index ", "new file", "deleted file",
                            "similarity", "rename ", "old mode", "new mode")):
            self.setFormat(0, len(text), self.META)
        elif text.startswith("+"):
            self.setFormat(0, len(text), self.ADD)
        elif text.startswith("-"):
            self.setFormat(0, len(text), self.DEL)
        elif text.startswith("@@"):
            self.setFormat(0, len(text), self.HUNK)


def hunk_title(line: DiffLine) -> str:
    h = line.hunk
    if h.first == h.last:
        text = _("Hunk {n} : Line {line}").format(n=h.number, line=h.first)
    else:
        text = _("Hunk {n} : Lines {first}-{last}").format(n=h.number, first=h.first, last=h.last)
    return f"{text}    {h.context}" if h.context else text


class _Gutter(QWidget):
    """Old and new line numbers, painted beside the diff text."""

    BG = QColor("#f4f4f4")
    FG = QColor("#888888")
    ADD = QColor("#c6ecc6")
    DEL = QColor("#f5caca")
    HUNK = QColor("#e8eefb")

    def paintEvent(self, event):  # noqa: N802 - Qt API
        view = self.parent()
        p = QPainter(self)
        p.fillRect(event.rect(), self.BG)
        numbers = view.numbers
        if not numbers:
            return
        col = view.digit_width * (view.digits + 1)
        block = view.firstVisibleBlock()
        offset = view.contentOffset()
        h = view.fontMetrics().height()
        while block.isValid():
            geo = view.blockBoundingGeometry(block).translated(offset)
            if geo.top() > event.rect().bottom():
                break
            n = block.blockNumber()
            if block.isVisible() and n < len(numbers):
                line = numbers[n]
                row = QRect(0, int(geo.top()), self.width(), int(geo.height()))
                if line.hunk is not None:
                    p.fillRect(row, self.HUNK)
                elif line.old is None and line.new is not None:
                    p.fillRect(row, self.ADD)
                elif line.new is None and line.old is not None:
                    p.fillRect(row, self.DEL)
                p.setPen(self.FG)
                for i, value in enumerate((line.old, line.new)):
                    if value is not None:
                        p.drawText(QRect(i * col, int(geo.top()), col - view.digit_width // 2, h),
                                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                   str(value))
            block = block.next()
        p.setPen(QColor("#d0d0d0"))
        p.drawLine(self.width() - 1, event.rect().top(), self.width() - 1, event.rect().bottom())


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
        self.numbers: list[DiffLine] = []
        self.digits = 0
        self._gutter = _Gutter(self)
        self.updateRequest.connect(self._update_gutter)
        self._update_margins()

    @property
    def digit_width(self) -> int:
        return self.fontMetrics().horizontalAdvance("9")

    def gutter_width(self) -> int:
        if not self.numbers:
            return 0
        return self.digit_width * (self.digits + 1) * 2 + 4

    def _update_margins(self) -> None:
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)
        self._gutter.setVisible(bool(self.numbers))

    def _update_gutter(self, rect, dy) -> None:
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._place_gutter()

    _ROW_BG = {"hunk": QColor("#e8eefb"), "add": QColor("#dcf5dc"), "del": QColor("#fbe0e0")}

    def paintEvent(self, event):  # noqa: N802 - Qt API
        # Full-width backgrounds for hunk headers and added/removed lines.
        if self.numbers:
            p = QPainter(self.viewport())
            block = self.firstVisibleBlock()
            offset = self.contentOffset()
            width = self.viewport().width()
            while block.isValid():
                geo = self.blockBoundingGeometry(block).translated(offset)
                if geo.top() > event.rect().bottom():
                    break
                n = block.blockNumber()
                if n < len(self.numbers):
                    line = self.numbers[n]
                    kind = ("hunk" if line.hunk is not None else
                            "add" if line.old is None and line.new is not None else
                            "del" if line.new is None and line.old is not None else None)
                    if kind:
                        p.fillRect(QRect(0, int(geo.top()), width, int(geo.height())),
                                   self._ROW_BG[kind])
                block = block.next()
            p.end()
        super().paintEvent(event)

    def _place_gutter(self) -> None:
        cr = self.contentsRect()
        self._gutter.setGeometry(QRect(cr.left(), cr.top(), self.gutter_width(), cr.height()))

    def set_diff(self, diff: str, mode: str = "") -> None:
        self._diff = diff
        self.mode = mode
        numbers: list[DiffLine] = []
        if diff and "\0" in diff[:8000]:
            text = _("Binary file")
        else:
            if len(diff) > 2_000_000:
                diff = diff[:2_000_000] + "\n… " + _("diff truncated (too large)")
            numbers = number_lines(diff)
            lines = diff.split("\n")
            # Same number of lines as the diff, so hunk_at_line() still maps blocks to hunks.
            for i, line in enumerate(numbers):
                if line.hunk is not None:
                    lines[i] = hunk_title(line)
            text = "\n".join(lines).rstrip("\n")
        if not any(n.old is not None or n.new is not None for n in numbers):
            numbers = []
        last = max((max(n.old or 0, n.new or 0) for n in numbers), default=0)
        self.numbers = self._hl.numbers = numbers
        self.digits = max(len(str(last)), 3)
        self._update_margins()
        self._place_gutter()
        self.setPlainText(text)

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

