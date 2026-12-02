# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Shared UI helpers: lane colors, fonts, background worker, dialogs."""
from __future__ import annotations

import re
import traceback
from typing import Any, Callable

from PyQt6.QtCore import QObject, QRunnable, QSettings, QThreadPool, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

from .. import APP_NAME
from ..git.errors import explain
from ..git.repo import GitError, Operation, running
from ..i18n import _

LANE_COLORS = [
    "#1f77d0", "#e0533d", "#2ca25f", "#9c5bd6", "#f29d12",
    "#17a2b8", "#d63384", "#6c8a1a", "#8c564b", "#5a6acf",
]

STATUS_COLORS = {
    "M": "#d08b0b", "A": "#2ca25f", "D": "#d9363e", "R": "#5a6acf",
    "C": "#5a6acf", "?": "#7a7a7a", "U": "#d63384", "T": "#d08b0b",
}

_STATUS_LABELS = {
    "M": "Modified", "A": "Added", "D": "Deleted", "R": "Renamed",
    "C": "Copied", "?": "Untracked", "U": "Conflicted", "T": "Type changed",
}


def status_label(status: str) -> str:
    return _(_STATUS_LABELS.get(status, status))


def lane_color(index: int) -> QColor:
    return QColor(LANE_COLORS[index % len(LANE_COLORS)])


def mono_font() -> QFont:
    f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    f.setPointSize(max(f.pointSize(), 10))
    return f


def show_error(parent: QWidget | None, exc: BaseException | str, title: str | None = None) -> None:
    if isinstance(exc, GitError):
        text = exc.stderr or str(exc)
        detail = "git " + " ".join(exc.args_list)
    else:
        text = str(exc)
        detail = ""
    hint = explain(text)
    if hint:   # plain-language explanation first, git's own (English) text below
        detail = text + ("\n\n" + detail if detail else "")
        text = hint
    box = QMessageBox(QMessageBox.Icon.Warning, title or _("Git error"),
                      text or _("Unknown error"), parent=parent)
    if detail:
        box.setInformativeText(detail)
    box.exec()


def confirm(parent: QWidget | None, title: str, text: str, action: str | None = None,
            danger: bool = True) -> bool:
    """Ask before a delete / remove / discard. Returns True only on explicit OK.

    ``action`` is the label of the confirm button (e.g. "Delete"); Cancel is the
    default button so pressing Enter never deletes anything by accident."""
    box = QMessageBox(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question,
                      title, text, parent=parent)
    ok = box.addButton(action or _("Delete"), QMessageBox.ButtonRole.DestructiveRole
                       if danger else QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(_("Cancel"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is ok


def ask(parent: QWidget | None, title: str, text: str, action: str | None = None) -> bool:
    """Non-destructive yes/no question with a translated confirm button."""
    return confirm(parent, title, text, action or _("OK"), danger=False)


class _Signals(QObject):
    done = pyqtSignal(object)
    failed = pyqtSignal(object)


class _Job(QRunnable):
    def __init__(self, fn: Callable[[], Any]):
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as exc:  # noqa: BLE001 - forwarded to the UI
            if not isinstance(exc, GitError):
                traceback.print_exc()
            self.signals.failed.emit(exc)
        else:
            self.signals.done.emit(result)


_alive: set[_Job] = set()


def run_async(fn: Callable[[], Any], on_done: Callable[[Any], None] | None = None,
              on_error: Callable[[BaseException], None] | None = None) -> None:
    """Run ``fn`` on a worker thread; call back on the UI thread."""
    job = _Job(fn)
    job.setAutoDelete(False)
    _alive.add(job)

    def finish(cb, value):
        _alive.discard(job)
        if cb:
            cb(value)

    job.signals.done.connect(lambda v: finish(on_done, v))
    job.signals.failed.connect(lambda e: finish(on_error, e))
    QThreadPool.globalInstance().start(job)


# -- progress window ---------------------------------------------------------
class ProgressDialog(QDialog):
    """Shows what a git operation is doing: live output, progress bar, Stop button.

    The worker thread calls :meth:`post` (thread-safe); the result is reported with
    :meth:`finish_ok`, :meth:`finish_error` or :meth:`finish_cancelled`."""

    _line = pyqtSignal(str)
    stop_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None, title: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(640, 360)
        self.running = True
        self.was_shown = False
        self._settings = QSettings(APP_NAME, APP_NAME)

        self.status = QLabel("<b>{}</b>".format(_("{op} in progress…").format(op=title)))
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(mono_font())
        self.log.setMaximumBlockCount(5000)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.autoclose = QCheckBox(_("Close this window when the operation succeeds"))
        self.autoclose.setChecked(self._settings.value("progress_autoclose", True, bool))
        self.autoclose.toggled.connect(lambda on: self._settings.setValue("progress_autoclose", on))
        self.stop_btn = QPushButton(_("Stop"))
        self.stop_btn.clicked.connect(self._stop)
        self.close_btn = QPushButton(_("Close"))
        self.close_btn.clicked.connect(self.accept)
        self.close_btn.hide()

        bottom = QHBoxLayout()
        bottom.addWidget(self.autoclose)
        bottom.addStretch()
        bottom.addWidget(self.stop_btn)
        bottom.addWidget(self.close_btn)
        v = QVBoxLayout(self)
        v.addWidget(self.status)
        v.addWidget(self.bar)
        v.addWidget(self.log, 1)
        v.addLayout(bottom)
        self._line.connect(self._append)

    # called from the worker thread
    def post(self, text: str) -> None:
        self._line.emit(text)

    def show_now(self) -> None:
        if self.running and not self.isVisible():
            self.was_shown = True
            self.show()

    def _append(self, text: str) -> None:
        m = re.search(r"(\d+)% \(", text)
        if m:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(m.group(1)))
        # "Receiving objects:  42% (…)" updates replace the previous line of the same kind.
        last = self.log.document().lastBlock().text()
        key = text.split(":", 1)[0]
        if m and last.split(":", 1)[0] == key and re.search(r"\d+% \(", last):
            cur = self.log.textCursor()
            cur.movePosition(cur.MoveOperation.End)
            cur.select(cur.SelectionType.BlockUnderCursor)
            cur.removeSelectedText()
        self.log.appendPlainText(text)
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def _stop(self) -> None:
        self.stop_btn.setEnabled(False)
        self.status.setText("<b>{}</b>".format(_("Stopping…")))
        self.stop_requested.emit()

    def _done(self, text: str, color: str) -> None:
        self.running = False
        self.status.setText(f"<b style='color:{color}'>{text}</b>")
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.stop_btn.hide()
        self.close_btn.show()
        self.close_btn.setDefault(True)
        self.close_btn.setFocus()

    def finish_ok(self) -> None:
        self._done(_("Completed"), "#2ca25f")
        if not self.isVisible():
            self.deleteLater()
        elif self.autoclose.isChecked():
            QTimer.singleShot(700, self.accept)

    def finish_cancelled(self) -> None:
        self._done(_("Stopped. The repository was left as git leaves it after an interruption."),
                   "#e07b17")
        self.show_now()

    def finish_error(self, exc: BaseException) -> None:
        """Show the error in this window (opened if it was still hidden)."""
        text = exc.stderr if isinstance(exc, GitError) else str(exc)
        hint = explain(text)
        self._done(_("Failed") + (" — " + hint if hint else ""), "#d9363e")
        if text and text.strip().splitlines()[-1] not in self.log.toPlainText():
            self.log.appendPlainText(text)
        self.running = False
        self.was_shown = True
        self.show()

    def discard(self) -> None:
        self.running = False
        self.hide()
        self.deleteLater()

    def accept(self) -> None:
        super().accept()
        self.deleteLater()

    def reject(self) -> None:   # Esc / window close button
        if self.running:
            self._stop()
            return
        super().reject()
        self.deleteLater()


def run_operation(parent: QWidget, title: str, fn: Callable[[], Any],
                  on_done: Callable[[Any, ProgressDialog], None],
                  on_error: Callable[[BaseException, ProgressDialog], None],
                  show_now: bool = True) -> ProgressDialog:
    """Run ``fn`` on a worker thread with a progress window and a Stop button.

    ``show_now=False`` opens the window only if the operation takes more than a moment."""
    dlg = ProgressDialog(parent, title)
    op = Operation(on_output=dlg.post)
    dlg.stop_requested.connect(op.cancel)

    def job():
        with running(op):
            return fn()

    if show_now:
        dlg.show_now()
    else:
        QTimer.singleShot(500, dlg.show_now)
    run_async(job, lambda r: on_done(r, dlg), lambda e: on_error(e, dlg))
    return dlg
