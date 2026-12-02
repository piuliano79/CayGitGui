# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Left sidebar: workspace views, branches, tags, remotes and stashes."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import (
    QFrame, QLineEdit, QMenu, QStyle, QStyledItemDelegate, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ..git.repo import Ref, Stash, Submodule
from ..i18n import _
from .common import confirm
from .icons import AMBER, BLUE, GRAY, GREEN, PURPLE, TEAL, icon

if TYPE_CHECKING:
    from .repo_widget import RepoWidget

ROLE_KIND = Qt.ItemDataRole.UserRole
ROLE_DATA = Qt.ItemDataRole.UserRole + 1
ROLE_BADGES = Qt.ItemDataRole.UserRole + 2   # list of (text, bg color)
ROLE_SEARCH = Qt.ItemDataRole.UserRole + 3   # text matched by the filter


def _track_badges(track: str) -> list[tuple[str, str]]:
    badges = []
    ahead = re.search(r"ahead (\d+)", track)
    behind = re.search(r"behind (\d+)", track)
    if ahead:
        badges.append((f"↑{ahead.group(1)}", "#2ca25f"))
    if behind:
        badges.append((f"↓{behind.group(1)}", "#e07b17"))
    if "gone" in track:
        badges.append(("✕", "#9aa3ad"))
    return badges


class _Delegate(QStyledItemDelegate):
    """Taller rows, section headers in small caps, colored badges on the right."""

    def sizeHint(self, option, index):  # noqa: N802
        sz = super().sizeHint(option, index)
        kind = index.data(ROLE_KIND) or ""
        return QSize(sz.width(), 28 if kind.startswith("section:") else 24)

    def paint(self, painter: QPainter, option, index) -> None:
        badges = index.data(ROLE_BADGES) or []
        if not badges:
            return super().paint(painter, option, index)
        fm = QFontMetrics(option.font)
        widths = [fm.horizontalAdvance(t) + 12 for t, _c in badges]
        reserved = sum(widths) + 4 * len(widths) + 6
        opt = type(option)(option)
        opt.rect = option.rect.adjusted(0, 0, -reserved, 0)
        super().paint(painter, opt, index)
        # Paint the selection over the reserved area too, so the row looks whole.
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect.adjusted(option.rect.width() - reserved, 0, 0, 0),
                             option.palette.highlight())
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = option.rect.right() - reserved + 6
        r = option.rect
        for (text, color), w in zip(badges, widths):
            box = QRectF(x, r.top() + (r.height() - 16) / 2, w, 16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(box, 8, 8)
            painter.setPen(QColor("white"))
            f = QFont(option.font)
            f.setBold(True)
            f.setPointSizeF(max(f.pointSizeF() - 1, 7))
            painter.setFont(f)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            x += w + 4
        painter.restore()


class Sidebar(QWidget):
    view_requested = pyqtSignal(str)   # "status" or "history"
    ref_selected = pyqtSignal(str)     # sha

    def __init__(self, rw: "RepoWidget"):
        super().__init__()
        self.rw = rw
        self.filter = QLineEdit()
        self.filter.setPlaceholderText(_("Filter branches, tags…"))
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.setRootIsDecorated(True)
        self.tree.setAnimated(True)
        self.tree.setFrameShape(QFrame.Shape.NoFrame)
        self.tree.setItemDelegate(_Delegate(self.tree))
        self.tree.setIconSize(QSize(16, 16))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.setStyleSheet("QTreeWidget { background: palette(window); }")
        self._expanded: dict[str, bool] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(self.filter)
        lay.addWidget(self.tree)

    # -- building ----------------------------------------------------------
    def _section(self, title: str, key: str, icon_name: str, count: int | None = None,
                 default_open: bool = True) -> QTreeWidgetItem:
        item = QTreeWidgetItem([title.upper()])
        f = QFont()
        f.setBold(True)
        f.setPointSizeF(max(f.pointSizeF() - 1, 7))
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
        item.setFont(0, f)
        item.setForeground(0, QColor("#6b7685"))
        item.setIcon(0, icon(icon_name))
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setData(0, ROLE_KIND, "section:" + key)
        if count:
            item.setData(0, ROLE_BADGES, [(str(count), "#9aa3ad")])
        self.tree.addTopLevelItem(item)
        item.setExpanded(self._expanded.get(key, default_open))
        return item

    def _folder(self, parent: QTreeWidgetItem, parts: list[str], cache: dict, key: str) -> QTreeWidgetItem:
        """Group "feature/login" under a "feature" folder, like most Git GUIs."""
        node = parent
        path = key
        for part in parts:
            path += "/" + part
            if path not in cache:
                it = QTreeWidgetItem(node, [part])
                it.setIcon(0, icon("folder"))
                it.setData(0, ROLE_KIND, "folder:" + path)
                it.setData(0, ROLE_SEARCH, "")
                it.setFlags(Qt.ItemFlag.ItemIsEnabled)
                it.setExpanded(self._expanded.get(path, True))
                cache[path] = it
            node = cache[path]
        return node

    def _remember_expanded(self) -> None:
        def walk(item: QTreeWidgetItem):
            kind = item.data(0, ROLE_KIND) or ""
            if kind.startswith(("section:", "folder:", "remote:")):
                self._expanded[kind.split(":", 1)[1]] = item.isExpanded()
            for i in range(item.childCount()):
                walk(item.child(i))
        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))

    def load(self, refs: list[Ref], stashes: list[Stash], remotes: list[str], view: str,
             changes: int = 0, submodules: list[Submodule] = (), lfs_count: int = 0,
             lfs_ok: bool = True) -> None:
        self._remember_expanded()
        self.tree.clear()

        ws = self._section(_("Workspace"), "ws", "workspace")
        for key, label, ic in (("status", _("File status"), "status"),
                               ("history", _("History"), "history")):
            it = QTreeWidgetItem(ws, [label])
            it.setIcon(0, icon(ic, BLUE))
            it.setData(0, ROLE_KIND, "view")
            it.setData(0, ROLE_DATA, key)
            if key == "status" and changes:
                it.setData(0, ROLE_BADGES, [(str(changes), "#e07b17")])
            if key == view:
                self.tree.setCurrentItem(it)
        ws.setExpanded(True)

        branches = [r for r in refs if r.kind == "branch"]
        br = self._section(_("Branches"), "branches", "branch", len(branches))
        folders: dict = {}
        for r in branches:
            *dirs, leaf = r.name.split("/")
            parent = self._folder(br, dirs, folders, "b") if dirs else br
            it = QTreeWidgetItem(parent, [leaf])
            it.setIcon(0, icon("branch_head", GREEN) if r.is_head else icon("branch", BLUE))
            it.setData(0, ROLE_KIND, "branch")
            it.setData(0, ROLE_DATA, r)
            it.setData(0, ROLE_SEARCH, r.name)
            it.setData(0, ROLE_BADGES, _track_badges(r.track))
            tip = f"{r.name} → {r.sha[:7]}"
            if r.upstream:
                tip += "\n" + _("Upstream: {name}").format(name=r.upstream) + f" {r.track}"
            it.setToolTip(0, tip)
            if r.is_head:
                f = it.font(0)
                f.setBold(True)
                it.setFont(0, f)

        tags = [r for r in refs if r.kind == "tag"]
        tg = self._section(_("Tags"), "tags", "tag", len(tags), default_open=False)
        for r in reversed(tags):
            it = QTreeWidgetItem(tg, [r.name])
            it.setIcon(0, icon("tag", AMBER))
            it.setData(0, ROLE_KIND, "tag")
            it.setData(0, ROLE_DATA, r)
            it.setData(0, ROLE_SEARCH, r.name)

        rm = self._section(_("Remotes"), "remotes", "remote", len(remotes))
        for remote in remotes:
            ri = QTreeWidgetItem(rm, [remote])
            ri.setIcon(0, icon("remote", TEAL))
            ri.setData(0, ROLE_KIND, "remote:" + remote)
            ri.setData(0, ROLE_DATA, remote)
            ri.setData(0, ROLE_SEARCH, "")
            rfolders: dict = {}
            remote_refs = [r for r in refs if r.kind == "remote" and r.name.startswith(remote + "/")]
            if remote_refs:
                ri.setData(0, ROLE_BADGES, [(str(len(remote_refs)), "#9aa3ad")])
                ri.setToolTip(0, _("{count} remote branches").format(count=len(remote_refs)))
            for r in remote_refs:
                *dirs, leaf = r.name[len(remote) + 1:].split("/")
                parent = self._folder(ri, dirs, rfolders, "r/" + remote) if dirs else ri
                it = QTreeWidgetItem(parent, [leaf])
                it.setIcon(0, icon("branch", TEAL))
                it.setData(0, ROLE_KIND, "remote_branch")
                it.setData(0, ROLE_DATA, r)
                it.setData(0, ROLE_SEARCH, r.name)
            ri.setExpanded(self._expanded.get(remote, True))

        if submodules:
            sm = self._section(_("Submodules"), "submodules", "submodule", len(submodules))
            state_badge = {"uninitialized": ("—", "#9aa3ad"), "modified": ("≠", "#e07b17"),
                           "conflict": ("!", "#d9363e")}
            state_tip = {"ok": _("Checked out at the expected commit"),
                         "uninitialized": _("Not downloaded yet: double-click to download it"),
                         "modified": _("Checked out at a different commit than the repository expects"),
                         "conflict": _("Conflict")}
            for sub in submodules:
                it = QTreeWidgetItem(sm, [sub.path])
                it.setIcon(0, icon("submodule", GRAY if sub.state == "uninitialized" else TEAL))
                it.setData(0, ROLE_KIND, "submodule")
                it.setData(0, ROLE_DATA, sub)
                it.setData(0, ROLE_SEARCH, sub.path)
                if sub.state in state_badge:
                    it.setData(0, ROLE_BADGES, [state_badge[sub.state]])
                it.setToolTip(0, f"{sub.path} → {sub.sha[:7]} {sub.describe}\n{state_tip[sub.state]}")

        if lfs_count:
            lf = self._section("Git LFS", "lfs", "lfs", lfs_count, default_open=not lfs_ok)
            it = QTreeWidgetItem(lf, [_("{n} files stored in Git LFS").format(n=lfs_count)])
            it.setIcon(0, icon("lfs", BLUE))
            it.setData(0, ROLE_KIND, "lfs")
            it.setData(0, ROLE_SEARCH, "")
            if not lfs_ok:
                it.setText(0, _("git-lfs is not installed"))
                it.setData(0, ROLE_BADGES, [("!", "#d9363e")])
                it.setToolTip(0, _("Install it with 'sudo apt install git-lfs', run 'git lfs install' "
                                   "once, then pull again to download the real files."))

        st = self._section(_("Stashes"), "stashes", "stash", len(stashes))
        for s in stashes:
            it = QTreeWidgetItem(st, [s.message])
            it.setIcon(0, icon("stash", PURPLE))
            it.setToolTip(0, s.ref)
            it.setData(0, ROLE_KIND, "stash")
            it.setData(0, ROLE_DATA, s)
            it.setData(0, ROLE_SEARCH, s.message)
        self._apply_filter(self.filter.text())

    def _apply_filter(self, text: str) -> None:
        text = text.strip().lower()

        def walk(item: QTreeWidgetItem) -> bool:
            kind = item.data(0, ROLE_KIND) or ""
            visible_child = False
            for i in range(item.childCount()):
                visible_child |= walk(item.child(i))
            if kind in ("view",) or kind.startswith("section:"):
                visible = True
            elif item.childCount():
                visible = visible_child or not text
            else:
                visible = not text or text in (item.data(0, ROLE_SEARCH) or "").lower()
            item.setHidden(not visible)
            if text and visible_child:
                item.setExpanded(True)
            return visible and not kind.startswith("section:")

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))

    def select_view(self, view: str) -> None:
        ws = self.tree.topLevelItem(0)
        if ws is None:
            return
        for i in range(ws.childCount()):
            if ws.child(i).data(0, ROLE_DATA) == view:
                self.tree.setCurrentItem(ws.child(i))

    # -- interaction -------------------------------------------------------
    def _clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        kind = item.data(0, ROLE_KIND) or ""
        data = item.data(0, ROLE_DATA)
        if kind == "view":
            self.view_requested.emit(data)
        elif kind in ("branch", "tag", "remote_branch"):
            self.ref_selected.emit(data.sha)
        elif kind.startswith(("section:", "folder:", "remote:")):
            item.setExpanded(not item.isExpanded())

    def _double_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        kind = item.data(0, ROLE_KIND)
        data = item.data(0, ROLE_DATA)
        rw = self.rw
        if kind == "branch" and not data.is_head:
            rw.run_op(lambda: rw.repo.checkout(data.name), label=_("Check out"))
        elif kind == "remote_branch":
            rw.run_op(lambda: rw.repo.checkout_remote(data.name), label=_("Check out"))
        elif kind == "stash":
            rw.run_op(lambda: rw.repo.stash_apply(data.ref))
        elif kind == "submodule":
            if data.state == "uninitialized":
                rw.update_submodules([data.path])
            else:
                rw.open_submodule(data.path)

    def _menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        kind = item.data(0, ROLE_KIND) or ""
        data = item.data(0, ROLE_DATA)
        rw = self.rw
        repo = rw.repo
        current = repo.current_branch()
        m = QMenu(self)
        if kind == "branch":
            r: Ref = data
            if not r.is_head:
                m.addAction(_("Check out '{name}'").format(name=r.name),
                            lambda: rw.run_op(lambda: repo.checkout(r.name), label=_("Check out")))
                if current:
                    m.addAction(_("Merge '{src}' into '{dst}'").format(src=r.name, dst=current),
                                lambda: rw.merge(r.name))
                    m.addAction(_("Rebase '{src}' onto '{dst}'").format(src=current, dst=r.name),
                                lambda: rw.rebase(r.name))
            else:
                m.addAction(_("Push"), rw.push)
                m.addAction(_("Pull"), rw.pull)
            m.addAction(_("New branch from here…"), lambda: rw.create_branch_dialog(start=r.name))
            if not r.is_head:
                m.addSeparator()
                m.addAction(_("Delete '{name}'…").format(name=r.name), lambda: self._delete_branch(r))
        elif kind == "remote_branch":
            r = data
            m.addAction(_("Check out '{name}'").format(name=r.name),
                        lambda: rw.run_op(lambda: repo.checkout_remote(r.name), label=_("Check out")))
            if current:
                m.addAction(_("Merge '{src}' into '{dst}'").format(src=r.name, dst=current),
                            lambda: rw.merge(r.name))
            m.addAction(_("New branch from here…"), lambda: rw.create_branch_dialog(start=r.name))
            m.addSeparator()
            m.addAction(_("Delete '{name}' from the remote…").format(name=r.name),
                        lambda: self._delete_remote_branch(r))
        elif kind == "tag":
            r = data
            m.addAction(_("Check out '{name}'").format(name=r.name),
                        lambda: rw.run_op(lambda: repo.checkout(r.name), label=_("Check out")))
            m.addAction(_("Push tag"), lambda: rw.run_op(lambda: repo.push_tag(r.name), network=True, label=_("Push tag")))
            m.addSeparator()
            m.addAction(_("Delete tag '{name}'…").format(name=r.name), lambda: self._delete_tag(r))
        elif kind == "stash":
            s: Stash = data
            m.addAction(_("Apply"), lambda: rw.run_op(lambda: repo.stash_apply(s.ref)))
            m.addAction(_("Apply and delete (pop)"),
                        lambda: rw.run_op(lambda: repo.stash_apply(s.ref, pop=True)))
            m.addSeparator()
            m.addAction(_("Delete stash…"), lambda: self._drop_stash(s))
        elif kind.startswith("remote:"):
            name = data
            m.addAction(_("Fetch"), rw.fetch)
            self._ssh_action(m)
            m.addSeparator()
            m.addAction(_("Remove remote '{name}'…").format(name=name), lambda: self._remove_remote(name))
        elif kind == "submodule":
            sub: Submodule = data
            if sub.state != "uninitialized":
                m.addAction(_("Open"), lambda: rw.open_submodule(sub.path))
            m.addAction(_("Update"), lambda: rw.update_submodules([sub.path]))
        elif kind == "section:submodules":
            m.addAction(_("Update all submodules"), lambda: rw.update_submodules())
        elif kind == "section:remotes":
            m.addAction(_("Fetch"), rw.fetch)
            m.addAction(_("Add remote…"), rw.add_remote_dialog)
            self._ssh_action(m)
        else:
            return
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _ssh_action(self, m: QMenu) -> None:
        if not self.rw.repo.https_remotes():
            return
        a = m.addAction(_("Use saved SSH keys for HTTPS remotes"))
        a.setCheckable(True)
        a.setChecked(self.rw.repo.ssh_over_https)
        a.toggled.connect(self.rw.set_use_ssh_keys)

    def _delete_branch(self, r: Ref) -> None:
        if not confirm(self, _("Delete branch"),
                       _("Delete the local branch '{name}'?").format(name=r.name)):
            return
        try:
            self.rw.repo.delete_branch(r.name)
        except Exception as exc:  # noqa: BLE001
            msg = getattr(exc, "stderr", str(exc))
            if confirm(self, _("Delete branch"),
                       msg + "\n\n" + _("The branch is not merged. Delete it anyway? "
                                        "Its commits may be lost."),
                       _("Force delete")):
                self.rw.run_op(lambda: self.rw.repo.delete_branch(r.name, force=True))
                return
        self.rw.refresh()

    def _delete_remote_branch(self, r: Ref) -> None:
        if confirm(self, _("Delete remote branch"),
                   _("Delete '{name}' from the remote server? This affects everyone "
                     "who works on it.").format(name=r.name)):
            self.rw.run_op(lambda: self.rw.repo.delete_remote_branch(r.name), network=True,
                           label=_("Delete remote branch"))

    def _delete_tag(self, r: Ref) -> None:
        if confirm(self, _("Delete tag"), _("Delete the local tag '{name}'?").format(name=r.name)):
            self.rw.run_op(lambda: self.rw.repo.delete_tag(r.name))

    def _drop_stash(self, s: Stash) -> None:
        if confirm(self, _("Delete stash"),
                   _("Delete the stash '{name}'? This cannot be undone.").format(name=s.message)):
            self.rw.run_op(lambda: self.rw.repo.stash_drop(s.ref))

    def _remove_remote(self, name: str) -> None:
        if confirm(self, _("Remove remote"),
                   _("Remove the remote '{name}' from this repository? Its remote branches "
                     "disappear from the list; nothing is deleted on the server.").format(name=name),
                   _("Remove")):
            self.rw.run_op(lambda: self.rw.repo.remove_remote(name))
