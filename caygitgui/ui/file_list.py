# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""File status view: staged / unstaged files, diff with hunk staging, commit box."""
from __future__ import annotations

import posixpath
from functools import lru_cache
from typing import TYPE_CHECKING

from PyQt6.QtCore import QItemSelectionModel, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu,
    QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from ..git.diff import hunk_patch
from ..git.repo import FileChange, WorkingStatus, gitignore_pattern
from ..i18n import _
from .common import STATUS_COLORS, ask, confirm, show_error, status_label
from .diff_view import DiffView

if TYPE_CHECKING:
    from .repo_widget import RepoWidget


@lru_cache(maxsize=None)
def status_icon(status: str) -> QIcon:
    pm = QPixmap(16, 16)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(STATUS_COLORS.get(status, "#888888")))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(0.5, 0.5, 15, 15), 3, 3)
    f = QFont()
    f.setPixelSize(11)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("white"))
    p.drawText(QRectF(0, 0, 16, 16), Qt.AlignmentFlag.AlignCenter, status)
    p.end()
    return QIcon(pm)


class _FileList(QListWidget):
    space_pressed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def keyPressEvent(self, event):  # noqa: N802
        # Space acts on the whole selection (Qt would otherwise toggle one item).
        if event.key() == Qt.Key.Key_Space and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            if self.selectedItems():
                self.space_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def set_changes(self, changes: list[FileChange], select_first: bool = False) -> bool:
        """Fill the list, keeping the selection. Returns True if it auto-selected
        the next file after the previous selection moved away."""
        selected = {c.path for c in self.selected_changes()}
        current = self.currentItem().data(Qt.ItemDataRole.UserRole).path if self.currentItem() else None
        current_row = self.currentRow()
        self.blockSignals(True)
        self.clear()
        restored = False
        for c in changes:
            item = QListWidgetItem(status_icon(c.status), c.display)
            item.setData(Qt.ItemDataRole.UserRole, c)
            item.setToolTip(status_label(c.status))
            self.addItem(item)
            if c.path in selected:
                item.setSelected(True)
                restored = True
            if c.path == current:
                self.setCurrentItem(item, QItemSelectionModel.SelectionFlag.NoUpdate)
        # After the selected files moved to the other list, keep the cursor on
        # the next file so pressing Space repeatedly walks down the list.
        auto = False
        if select_first and not restored and self.count():
            row = min(max(current_row, 0), self.count() - 1)
            self.setCurrentRow(row, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            auto = True
        self.blockSignals(False)
        return auto

    def selected_changes(self) -> list[FileChange]:
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.selectedItems()]


class FileStatusView(QWidget):
    _committed = pyqtSignal()   # emitted from the worker thread once the commit exists

    def __init__(self, rw: "RepoWidget"):
        super().__init__()
        self._committed.connect(self._after_commit)
        self.rw = rw
        self.status = WorkingStatus()
        self._shown: tuple[str, str] | None = None  # (which list, path)

        self.staged = _FileList()
        self.staged.itemSelectionChanged.connect(lambda: self._on_select(self.staged, "staged"))
        self.staged.itemDoubleClicked.connect(lambda _i: self.unstage_selected())
        self.staged.space_pressed.connect(self.unstage_selected)
        self.staged.customContextMenuRequested.connect(lambda p: self._menu(self.staged, p, True))
        btn_unstage_all = QPushButton(_("Unstage all"))
        btn_unstage_all.clicked.connect(self.unstage_all)
        btn_unstage = QPushButton(_("Unstage selected"))
        btn_unstage.clicked.connect(self.unstage_selected)
        self.staged_label = QLabel()

        self.unstaged = _FileList()
        self.unstaged.itemSelectionChanged.connect(lambda: self._on_select(self.unstaged, "unstaged"))
        self.unstaged.itemDoubleClicked.connect(lambda _i: self.stage_selected())
        self.unstaged.space_pressed.connect(self.stage_selected)
        self.unstaged.customContextMenuRequested.connect(lambda p: self._menu(self.unstaged, p, False))
        btn_stage_all = QPushButton(_("Stage all"))
        btn_stage_all.clicked.connect(self.stage_all)
        btn_stage = QPushButton(_("Stage selected"))
        btn_stage.clicked.connect(self.stage_selected)
        self.unstaged_label = QLabel()

        hint = QLabel(_("Tip: select files and press Space to stage or unstage them."))
        hint.setStyleSheet("color: gray")
        hint.setWordWrap(True)

        def box(label, lst, *widgets):
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(4, 4, 4, 4)
            h = QHBoxLayout()
            h.addWidget(label)
            h.addStretch()
            for b in widgets:
                h.addWidget(b)
            v.addLayout(h)
            v.addWidget(lst)
            return w

        lists = QSplitter(Qt.Orientation.Vertical)
        lists.addWidget(box(self.staged_label, self.staged, btn_unstage, btn_unstage_all))
        unstaged_box = box(self.unstaged_label, self.unstaged, btn_stage, btn_stage_all)
        unstaged_box.layout().addWidget(hint)
        lists.addWidget(unstaged_box)

        self.diff = DiffView()
        self.diff.hunk_action.connect(self._hunk_action)

        top = QSplitter(Qt.Orientation.Horizontal)
        top.addWidget(lists)
        top.addWidget(self.diff)
        top.setSizes([400, 700])

        self.message = QPlainTextEdit()
        self.message.setPlaceholderText(_("Commit message"))
        self.message.setMaximumHeight(110)
        self.amend = QCheckBox(_("Amend last commit"))
        self.amend.toggled.connect(self._on_amend)
        self.push_after = QCheckBox(_("Push changes immediately"))
        self.commit_btn = QPushButton(_("Commit"))
        self.commit_btn.setDefault(True)
        self.commit_btn.clicked.connect(self.commit)
        # Wide enough for the longer label, so toggling the checkbox doesn't resize it.
        widths = []
        for label in (_("Commit and push"), _("Commit")):
            self.commit_btn.setText(label)
            widths.append(self.commit_btn.sizeHint().width())
        # plus some breathing room around the text
        self.commit_btn.setMinimumWidth(max(widths) + 2 * self.commit_btn.fontMetrics().horizontalAdvance("M"))
        self.push_after.toggled.connect(self._update_commit_label)
        self.author_label = QLabel()
        self.author_label.setStyleSheet("color: gray")

        cbox = QWidget()
        cv = QVBoxLayout(cbox)
        cv.setContentsMargins(4, 4, 4, 4)
        cv.addWidget(self.author_label)
        cv.addWidget(self.message)
        ch = QHBoxLayout()
        ch.addWidget(self.amend)
        ch.addWidget(self.push_after)
        ch.addStretch()
        ch.addWidget(self.commit_btn)
        cv.addLayout(ch)

        main = QSplitter(Qt.Orientation.Vertical)
        main.addWidget(top)
        main.addWidget(cbox)
        main.setStretchFactor(0, 1)
        main.setSizes([600, 170])

        # Shown while a merge / rebase / cherry-pick / revert is waiting for the user.
        self.op_bar = QWidget()
        self.op_bar.setStyleSheet("QWidget#opbar { background: #fff4d6; border-bottom: 1px solid #e0c56e; }"
                                  "QLabel { color: #5c4400; }")
        self.op_bar.setObjectName("opbar")
        self.op_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.op_label = QLabel()
        self.op_label.setWordWrap(True)
        self.op_continue = QPushButton(_("Continue"))
        self.op_continue.clicked.connect(self.rw.continue_operation)
        op_abort = QPushButton(_("Abort"))
        op_abort.clicked.connect(self.rw.abort_operation)
        oh = QHBoxLayout(self.op_bar)
        oh.setContentsMargins(8, 6, 8, 6)
        oh.addWidget(self.op_label, 1)
        oh.addWidget(self.op_continue)
        oh.addWidget(op_abort)
        self.op_bar.hide()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.op_bar)
        lay.addWidget(main)

    # -- data --------------------------------------------------------------
    def _update_op_bar(self) -> None:
        op = self.rw.operation
        self.op_bar.setVisible(op is not None)
        if not op:
            return
        conflicts = sum(1 for c in self.status.unstaged if c.status == "U")
        text = "<b>{}</b> — ".format(_("{op} in progress").format(op=self.rw.operation_name()))
        if conflicts:
            text += _("{n} conflicted files: right-click a file to keep one version, or edit "
                      "it and stage it.").format(n=conflicts)
        else:
            text += _("No conflicts left: press Continue to finish.")
        self.op_label.setText(text)
        self.op_continue.setEnabled(conflicts == 0)

    def load(self, status: WorkingStatus, moved_from: str | None = None) -> None:
        self.status = status
        self._update_op_bar()
        auto_staged = self.staged.set_changes(status.staged, select_first=moved_from == "staged")
        auto_unstaged = self.unstaged.set_changes(status.unstaged, select_first=moved_from == "unstaged")
        if auto_staged:
            self._shown = ("staged", self.staged.currentItem().data(Qt.ItemDataRole.UserRole).path)
        elif auto_unstaged:
            self._shown = ("unstaged", self.unstaged.currentItem().data(Qt.ItemDataRole.UserRole).path)
        self.staged_label.setText("<b>{}</b> ({})".format(_("Staged files"), len(status.staged)))
        self.unstaged_label.setText("<b>{}</b> ({})".format(_("Unstaged files"), len(status.unstaged)))
        name = self.rw.repo.git("config", "user.name", check=False).strip()
        email = self.rw.repo.git("config", "user.email", check=False).strip()
        self.author_label.setText(
            _("Author: {name} <{email}>").format(name=name, email=email) if name else
            _("Author not configured (git config user.name / user.email)"))
        self._refresh_diff()

    def _on_select(self, lst: _FileList, which: str) -> None:
        if not lst.selectedItems():
            return
        other = self.unstaged if lst is self.staged else self.staged
        other.blockSignals(True)
        other.clearSelection()
        other.blockSignals(False)
        cur = lst.currentItem()
        item = cur if cur and cur.isSelected() else lst.selectedItems()[0]
        change: FileChange = item.data(Qt.ItemDataRole.UserRole)
        self._shown = (which, change.path)
        self._refresh_diff()

    def _shown_change(self) -> FileChange | None:
        if not self._shown:
            return None
        which, path = self._shown
        changes = self.status.staged if which == "staged" else self.status.unstaged
        return next((c for c in changes if c.path == path), None)

    def _refresh_diff(self) -> None:
        change = self._shown_change()
        if change is None:
            self._shown = None
            self.diff.clear_diff()
            return
        which = self._shown[0]
        try:
            text = self.rw.repo.diff_file(change.path, staged=which == "staged",
                                          untracked=change.status == "?")
        except Exception as exc:  # noqa: BLE001
            self.diff.setPlainText(str(exc))
            return
        mode = "" if change.status in "?U" else which
        self.diff.set_diff(text, mode)

    # -- actions -----------------------------------------------------------
    def _do(self, fn, moved_from: str | None = None) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            show_error(self, exc)
        self.rw.refresh(moved_from=moved_from)

    def stage_selected(self) -> None:
        paths = [c.path for c in self.unstaged.selected_changes()]
        if paths:
            self._do(lambda: self.rw.repo.stage(paths), "unstaged")
            self.unstaged.setFocus()

    def unstage_selected(self) -> None:
        sel = self.staged.selected_changes()
        paths = [c.path for c in sel] + [c.orig_path for c in sel if c.orig_path]
        if paths:
            self._do(lambda: self.rw.repo.unstage(paths), "staged")
            self.staged.setFocus()

    def stage_all(self) -> None:
        self._do(self.rw.repo.stage_all)

    def unstage_all(self) -> None:
        self._do(self.rw.repo.unstage_all)

    def discard(self, changes: list[FileChange]) -> None:
        if not changes:
            return
        names = "\n".join(c.path for c in changes[:15]) + ("\n…" if len(changes) > 15 else "")
        if confirm(self, _("Discard changes"),
                   _("Discard the changes to these files? Untracked files will be deleted. "
                     "This cannot be undone.") + "\n\n" + names, _("Discard")):
            self._do(lambda: self.rw.repo.discard(changes))

    def _menu(self, lst: _FileList, pos, staged: bool) -> None:
        changes = lst.selected_changes()
        if not changes:
            return
        m = QMenu(self)
        conflicted = [c.path for c in changes if c.status == "U"]
        if conflicted and not staged:
            # During a rebase git's "ours" is the branch being rebased onto: swap the words.
            mine, theirs = ("theirs", "ours") if self.rw.operation == "rebase" else ("ours", "theirs")
            m.addAction(_("Resolve using my version"),
                        lambda: self._do(lambda: self.rw.repo.resolve_conflict(conflicted, mine)))
            m.addAction(_("Resolve using the incoming version"),
                        lambda: self._do(lambda: self.rw.repo.resolve_conflict(conflicted, theirs)))
            m.addAction(_("Mark as resolved (stage as it is)"), self.stage_selected)
            m.addSeparator()
        if staged:
            m.addAction(_("Unstage") + "\tSpace", self.unstage_selected)
        else:
            m.addAction(_("Stage") + "\tSpace", self.stage_selected)
            m.addSeparator()
            m.addAction(_("Discard changes…"), lambda: self.discard(changes))
            self._gitignore_menu(m, changes)
        m.addSeparator()
        m.addAction(_("Open file"), lambda: self.rw.open_path(changes[0].path))
        m.addAction(_("Show in folder"), lambda: self.rw.open_path(changes[0].path, folder=True))
        m.exec(lst.viewport().mapToGlobal(pos))

    def _gitignore_menu(self, m: QMenu, changes: list[FileChange]) -> None:
        """"Add to .gitignore" submenu; only untracked files can be ignored."""
        untracked = [c.path for c in changes if c.status == "?"]
        if not untracked:
            return
        sub = m.addMenu(_("Add to .gitignore"))
        if len(untracked) == 1:
            sub.addAction(_("This file ({name})").format(name=untracked[0]),
                          lambda: self.add_to_gitignore([gitignore_pattern(untracked[0])]))
        else:
            sub.addAction(_("These {count} files").format(count=len(untracked)),
                          lambda: self.add_to_gitignore([gitignore_pattern(p) for p in untracked]))
        exts = sorted({posixpath.splitext(p)[1] for p in untracked})
        if len(exts) == 1 and exts[0]:
            sub.addAction(_("All '*{ext}' files").format(ext=exts[0]),
                          lambda: self.add_to_gitignore(["*" + exts[0]]))
        dirs = sorted({posixpath.dirname(p) for p in untracked})
        if len(dirs) == 1 and dirs[0]:
            sub.addAction(_("The whole folder '{name}/'").format(name=dirs[0]),
                          lambda: self.add_to_gitignore([gitignore_pattern(dirs[0]) + "/"]))

    def add_to_gitignore(self, patterns: list[str]) -> None:
        self._do(lambda: self.rw.repo.add_to_gitignore(patterns), "unstaged")

    def _hunk_action(self, action: str, index: int) -> None:
        patch = hunk_patch(self.diff._diff, index)
        repo = self.rw.repo
        if action == "stage":
            self._do(lambda: repo.apply_patch(patch, cached=True))
        elif action == "unstage":
            self._do(lambda: repo.apply_patch(patch, cached=True, reverse=True))
        elif action == "discard":
            if confirm(self, _("Discard hunk"),
                       _("Discard this block of changes? This cannot be undone."), _("Discard")):
                self._do(lambda: repo.apply_patch(patch, cached=False, reverse=True))

    def _on_amend(self, on: bool) -> None:
        if on and not self.message.toPlainText().strip() and self.rw.repo.has_head():
            self.message.setPlainText(self.rw.repo.commit_message("HEAD").strip())

    def _after_commit(self) -> None:
        # The commit is made even if the push after it fails: the message is not needed any more.
        self.message.clear()
        self.amend.setChecked(False)

    def _update_commit_label(self) -> None:
        self.commit_btn.setText(_("Commit and push") if self.push_after.isChecked() else _("Commit"))

    def commit(self) -> None:
        msg = self.message.toPlainText().strip()
        if not msg:
            QMessageBox.information(self, _("Commit"), _("Write a commit message."))
            return
        amend = self.amend.isChecked()
        if not self.status.staged and not amend:
            if not self.status.unstaged:
                QMessageBox.information(self, _("Commit"), _("There is nothing to commit."))
                return
            if not ask(self, _("Commit"),
                       _("No files are staged. Stage all changes and commit?"), _("Stage all and commit")):
                return
        stage_all = not self.status.staged and not amend
        push = self.push_after.isChecked()
        repo = self.rw.repo
        state = {"committed": False}

        def work():
            # Commit and push run as one operation, in one progress window. If the push
            # fails and is retried (e.g. with SSH keys), the commit is not made twice.
            if not state["committed"]:
                if stage_all:
                    repo.stage_all()
                repo.commit(msg, amend=amend)   # hooks (pre-commit…) run here, output in the window
                state["committed"] = True
                self._committed.emit()
            if push:
                repo.push()

        self.rw.run_op(work, network=push, label=_("Commit and push") if push else _("Commit"))
