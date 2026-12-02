# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""One open repository: sidebar plus the File status / History views."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Callable

from PyQt6.QtCore import QSettings, QTimer, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QInputDialog, QLineEdit,
    QMessageBox, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import APP_NAME
from ..git.repo import GitCancelled, GitError, Repository, is_https_auth_error
from ..i18n import _
from .common import ask, confirm, run_async, run_operation, show_error
from .file_list import FileStatusView
from .history import HistoryView
from .sidebar import Sidebar


_lfs_state: list[bool] = []


def _lfs_installed() -> bool:
    if not _lfs_state:
        _lfs_state.append(Repository.lfs_installed())
    return _lfs_state[0]


HISTORY_PAGE = 3000   # commits loaded at a time; scrolling to the bottom loads more
AUTO_REFRESH_MS = 3000   # how often the visible repository is checked for outside changes


class RepoWidget(QWidget):
    busy_changed = pyqtSignal(bool, str)   # busy, message
    state_changed = pyqtSignal()           # refs / status changed (for toolbar badges)
    message = pyqtSignal(str)

    def __init__(self, repo: Repository):
        super().__init__()
        self.repo = repo
        repo.set_ssh_over_https(repo.path in self._ssh_repos())
        self.view = "history"
        self.busy = False
        self.ahead = 0
        self.behind = 0
        self.changes = 0
        self.log_limit = HISTORY_PAGE
        self.has_more_history = False
        self.operation: str | None = None
        self._fingerprint = ""
        self._dialog = None
        self._lfs_warned = False
        self._checking = False
        # Notice changes made outside the app (editor, terminal) and refresh by itself.
        self._watch = QTimer(self)
        self._watch.setInterval(AUTO_REFRESH_MS)
        self._watch.timeout.connect(self._check_for_changes)
        self._watch.start()

        self.sidebar = Sidebar(self)
        self.status_view = FileStatusView(self)
        self.history_view = HistoryView(self)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.status_view)
        self.stack.addWidget(self.history_view)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.sidebar)
        split.addWidget(self.stack)
        split.setStretchFactor(1, 1)
        split.setSizes([250, 1000])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

        self.sidebar.view_requested.connect(self.show_view)
        self.sidebar.ref_selected.connect(self._show_ref)
        self.refresh()
        self.show_view("status" if self.changes else "history")

    # -- views -------------------------------------------------------------
    def show_view(self, view: str) -> None:
        self.view = view
        self.stack.setCurrentWidget(self.status_view if view == "status" else self.history_view)
        if view == "history":
            self.history_view._maybe_load_more()
        self.sidebar.select_view(view)
        if view == "status":
            self.status_view.message.setFocus()

    def _show_ref(self, sha: str) -> None:
        # Select the commit in History without leaving the current view.
        self.history_view.select_sha(sha)

    def refresh(self, moved_from: str | None = None) -> None:
        if not os.path.isdir(self.repo.path):
            return
        try:
            status = self.repo.status()
            refs = self.repo.refs()
            stashes = self.repo.stashes()
            remotes = self.repo.remotes()
            commits = self.repo.log(limit=self.log_limit + 1)
            head = self.repo.head_sha()
            self.operation = self.repo.operation_in_progress()
            submodules = self.repo.submodules()
            lfs_count = len(self.repo.lfs_files())
            self._fingerprint = self.repo.state_fingerprint()
        except GitError as exc:
            self.message.emit(_("Refresh failed: {error}").format(error=exc.stderr))
            return
        self.has_more_history = len(commits) > self.log_limit
        commits = commits[:self.log_limit]
        self.changes = len(status.staged) + len(status.unstaged)
        head_ref = next((r for r in refs if r.is_head), None)
        track = head_ref.track if head_ref else ""
        m = re.search(r"ahead (\d+)", track)
        self.ahead = int(m.group(1)) if m else 0
        m = re.search(r"behind (\d+)", track)
        self.behind = int(m.group(1)) if m else 0

        self.sidebar.blockSignals(True)
        lfs_ok = not lfs_count or _lfs_installed()
        self.sidebar.load(refs, stashes, remotes, self.view, self.changes,
                          submodules=submodules, lfs_count=lfs_count, lfs_ok=lfs_ok)
        if not lfs_ok and not self._lfs_warned:
            self._lfs_warned = True
            self.message.emit(_("This repository uses Git LFS, but git-lfs is not installed: "
                                "large files are only small pointer files."))
        self.sidebar.blockSignals(False)
        self.status_view.load(status, moved_from)
        self.history_view.load(commits, head)
        self.state_changed.emit()

    def _check_for_changes(self) -> None:
        """Timer tick: compare the repository state on a worker thread; refresh if it changed."""
        win = self.window()
        if (self.busy or self._checking or not self.isVisible() or win.isMinimized()
                or QApplication.activeModalWidget() is not None or not os.path.isdir(self.repo.path)):
            return
        self._checking = True

        def compared(fp):
            self._checking = False
            if fp != self._fingerprint and not self.busy and QApplication.activeModalWidget() is None:
                self.refresh()

        def failed(_exc):
            self._checking = False

        run_async(self.repo.state_fingerprint, compared, failed)

    # -- running operations --------------------------------------------------
    def run_op(self, fn: Callable[[], object], network: bool = False,
               label: str = "", on_success: Callable[[], None] | None = None,
               conflicts_ok: bool = False) -> None:
        """Run a git operation on a worker thread, with a progress window, then refresh.

        With a ``label`` (pull, commit, merge…) the window opens at once; without one it
        opens only if the operation takes more than a moment. ``conflicts_ok``: a failure
        that leaves conflicted files is reported with the conflict help, not as an error."""
        if self.busy:
            self.message.emit(_("Another operation is in progress…"))
            return
        self._close_finished_dialog()
        self.busy = True
        title = label or _("Operation")
        self.busy_changed.emit(True, _("{op} in progress…").format(op=title))

        def done(_result, dlg):
            self.busy = False
            self.busy_changed.emit(False, _("{op} completed").format(op=title))
            dlg.finish_ok()
            self.refresh()
            if on_success:
                on_success()

        def failed(exc, dlg):
            self.busy = False
            self.busy_changed.emit(False, _("{op} failed").format(op=title))
            if isinstance(exc, GitCancelled):
                dlg.finish_cancelled()
                self.refresh()
                return
            if conflicts_ok and self._has_conflicts():
                dlg.discard()
                self.refresh()
                self._warn_conflicts()
                return
            if is_https_auth_error(exc) and not self.repo.ssh_over_https and self.repo.https_remotes():
                dlg.discard()
                if self._offer_ssh(exc):
                    self.run_op(fn, network, label, on_success, conflicts_ok)
                    return
                show_error(self, exc)
                self.refresh()
                return
            dlg.finish_error(exc)
            self.refresh()

        self._dialog = run_operation(self, f"{title} — {self.repo.name}" if label else self.repo.name,
                                     fn, done, failed, show_now=bool(label))

    def _close_finished_dialog(self) -> None:
        """Only one progress window at a time: a finished one left open (no auto-close)
        makes room for the next operation instead of piling up under it."""
        dlg, self._dialog = self._dialog, None
        if dlg is None:
            return
        try:
            if not dlg.running and dlg.isVisible():
                dlg.accept()
        except RuntimeError:   # already closed and deleted
            pass

    def _has_conflicts(self) -> bool:
        try:
            return any(c.status == "U" for c in self.repo.status().unstaged)
        except GitError:
            return False

    # -- SSH keys for HTTPS remotes -------------------------------------------
    @staticmethod
    def _ssh_repos() -> list[str]:
        return list(QSettings(APP_NAME, APP_NAME).value("ssh_over_https", [], list) or [])

    def set_use_ssh_keys(self, on: bool) -> None:
        """Remember per repository whether HTTPS remotes are reached with the saved SSH keys."""
        self.repo.set_ssh_over_https(on)
        repos = [p for p in self._ssh_repos() if p != self.repo.path] + ([self.repo.path] if on else [])
        QSettings(APP_NAME, APP_NAME).setValue("ssh_over_https", repos)
        self.message.emit(_("HTTPS remotes now use the saved SSH keys.") if on
                          else _("HTTPS remotes now ask for username and password."))

    def _offer_ssh(self, exc: BaseException) -> bool:
        """After a failed HTTPS login, offer to retry with the SSH keys. True = retry."""
        if self.repo.ssh_over_https or not is_https_auth_error(exc) or not self.repo.https_remotes():
            return False
        box = QMessageBox(QMessageBox.Icon.Question, _("Authentication required"),
                          _("The server asked for a username and password over HTTPS.\n\n"
                            "Connect with the SSH keys saved on this computer instead? "
                            "The repository settings are not changed; you can turn this off "
                            "from the remote's right-click menu."), parent=self)
        box.setDetailedText(getattr(exc, "stderr", str(exc)))
        use = box.addButton(_("Use SSH keys"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(use)
        box.exec()
        if box.clickedButton() is not use:
            return False
        self.set_use_ssh_keys(True)
        return True

    def update_submodules(self, paths: list[str] | None = None) -> None:
        self.run_op(lambda: self.repo.update_submodules(paths), network=True,
                    label=_("Update submodules"))

    def open_submodule(self, path: str) -> None:
        win = self.window()
        if hasattr(win, "open_repo"):
            win.open_repo(os.path.join(self.repo.path, path))

    def fetch(self) -> None:
        self.run_op(self.repo.fetch, network=True, label=_("Fetch"))

    def pull(self, rebase: bool = False) -> None:
        if not self._ensure_upstream():
            return
        self.run_op(lambda: self.repo.pull(rebase=rebase), network=True, label=_("Pull"))

    def _ensure_upstream(self) -> bool:
        """Before a pull: a branch that tracks no remote branch cannot be pulled.
        Offer to link it to the remote branch with the same name, or to publish it."""
        branch = self.repo.current_branch()
        if not branch or self.repo.upstream(branch):
            return True
        candidate = self.repo.remote_branch_for(branch)
        if candidate:
            if not ask(self, _("Pull"),
                       _("The branch '{branch}' is not linked to any remote branch.\n\n"
                         "Link it to '{remote}' and pull from there?").format(branch=branch, remote=candidate),
                       _("Link and pull")):
                return False
            try:
                self.repo.set_upstream(branch, candidate)
            except GitError as exc:
                show_error(self, exc)
                return False
            self.refresh()
            return True
        if ask(self, _("Pull"),
               _("The branch '{branch}' does not exist on the remote yet, so there is nothing "
                 "to pull.\n\nPublish it with a push?").format(branch=branch), _("Push")):
            self.push()
        return False

    def push(self) -> None:
        self.run_op(self.repo.push, network=True, label=_("Push"))

    def merge(self, branch: str | None = None) -> None:
        current = self.repo.current_branch()
        if not current:
            QMessageBox.information(self, _("Merge"), _("HEAD is detached: check out a branch before merging."))
            return
        no_ff = False
        if branch is None:
            dlg = _MergeDialog(self, current, [r.name for r in self.repo.refs()
                                               if r.kind in ("branch", "remote") and r.name != current])
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            branch, no_ff = dlg.branch.currentText(), dlg.no_ff.isChecked()
        self.run_op(lambda: self.repo.merge(branch, no_ff=no_ff), label=_("Merge"),
                    on_success=self._warn_conflicts, conflicts_ok=True)

    def rebase(self, onto: str) -> None:
        current = self.repo.current_branch()
        if ask(self, _("Rebase"),
               _("Rewrite the commits of '{src}' on top of '{dst}'?").format(src=current, dst=onto),
               _("Rebase")):
            self.run_op(lambda: self.repo.rebase(onto), label=_("Rebase"),
                        on_success=self._warn_conflicts, conflicts_ok=True)

    def load_more_history(self) -> None:
        if not self.has_more_history:
            return
        self.log_limit += HISTORY_PAGE
        self.refresh()
        self.message.emit(_("{n} commits loaded").format(n=len(self.history_view.model.commits)))
        # If the new rows still fit without scrolling, keep going (next event-loop turn).
        QTimer.singleShot(0, self.history_view._maybe_load_more)

    def _warn_conflicts(self) -> None:
        conflicts = [c for c in self.repo.status().unstaged if c.status == "U"]
        if conflicts:
            self.show_view("status")
            QMessageBox.warning(
                self, _("Conflicts"),
                _("There are {n} conflicted files. For each one, right-click it to keep one version, "
                  "or edit it and stage it. Then press Continue in the bar above the files "
                  "(or Abort to go back).").format(n=len(conflicts)))

    def continue_operation(self) -> None:
        op = self.operation
        if not op:
            return
        if any(c.status == "U" for c in self.repo.status().unstaged):
            QMessageBox.information(self, _("Conflicts"),
                                    _("Resolve and stage all conflicted files first."))
            return
        self.run_op(lambda: self.repo.continue_operation(op), label=self.operation_name(),
                    on_success=self._warn_conflicts, conflicts_ok=True)

    def operation_name(self) -> str:
        names = {"merge": _("Merge"), "rebase": _("Rebase"), "cherry-pick": _("Cherry-pick"),
                 "revert": _("Revert")}
        return names.get(self.operation or "", self.operation or "")

    def abort_operation(self) -> None:
        op = self.operation
        if op and confirm(self, _("Abort"),
                          _("Abort the {op} in progress and go back to how things were before it? "
                            "Conflict resolutions done so far are lost.").format(op=self.operation_name()),
                          _("Abort")):
            self.run_op(lambda: self.repo.abort_operation(op), label=_("Abort"))

    def create_branch_dialog(self, start: str | None = None) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle(_("New branch"))
        name = QLineEdit(self.repo.suggested_branch_name(start))
        name.selectAll()
        checkout = QCheckBox(_("Check out the new branch"))
        checkout.setChecked(True)
        form = QFormLayout(dlg)
        form.addRow(_("Branch name:"), name)
        form.addRow(_("Start from:"), QLineEdit(start or "HEAD", readOnly=True))
        form.addRow(checkout)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() == QDialog.DialogCode.Accepted and name.text().strip():
            n = name.text().strip().replace(" ", "-")
            self.run_op(lambda: self.repo.create_branch(n, start, checkout.isChecked()))

    def stash_dialog(self) -> None:
        if not self.changes:
            QMessageBox.information(self, _("Stash"), _("There are no changes to stash."))
            return
        msg, ok = QInputDialog.getText(self, _("Stash"), _("Message (optional):"))
        if ok:
            self.run_op(lambda: self.repo.stash_save(msg.strip()))

    def add_remote_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, _("Add remote"), _("Name:"), text="origin")
        if not ok or not name.strip():
            return
        url, ok = QInputDialog.getText(self, _("Add remote"), _("URL:"))
        if ok and url.strip():
            self.run_op(lambda: self.repo.add_remote(name.strip(), url.strip()))

    # -- desktop integration ----------------------------------------------
    def open_path(self, rel: str = "", folder: bool = False) -> None:
        path = os.path.join(self.repo.path, rel)
        if folder:
            path = os.path.dirname(path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def open_terminal(self) -> None:
        for term in ("x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal",
                     "kitty", "alacritty", "xterm"):
            exe = shutil.which(term)
            if exe:
                subprocess.Popen([exe], cwd=self.repo.path, start_new_session=True)
                return
        QMessageBox.information(self, _("Terminal"), _("No terminal emulator found."))


class _MergeDialog(QDialog):
    def __init__(self, parent, current: str, branches: list[str]):
        super().__init__(parent)
        self.setWindowTitle(_("Merge"))
        self.branch = QComboBox()
        self.branch.addItems(branches)
        self.branch.setEditable(True)
        self.no_ff = QCheckBox(_("Always create a merge commit (--no-ff)"))
        form = QFormLayout(self)
        form.addRow(_("Merge into '{name}':").format(name=current), self.branch)
        form.addRow(self.no_ff)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
