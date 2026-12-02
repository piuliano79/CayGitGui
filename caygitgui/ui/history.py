# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""History view: commit graph table, commit details, changed files and diff."""
from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView, QHeaderView, QInputDialog, QListWidget, QListWidgetItem, QMenu,
    QSplitter, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView,
    QTextBrowser, QVBoxLayout, QWidget,
)

from ..git.graph import GraphRow, layout
from ..git.repo import Commit
from ..i18n import _
from .common import confirm, lane_color, show_error, status_label
from .diff_view import DiffView
from .file_list import status_icon

if TYPE_CHECKING:
    from .repo_widget import RepoWidget

LANE_W = 14
ROW_H = 24

COL_GRAPH, COL_DESC, COL_DATE, COL_AUTHOR, COL_SHA = range(5)
HEADERS = ["Graph", "Description", "Date", "Author", "Commit"]


class CommitModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.commits: list[Commit] = []
        self.rows: list[GraphRow] = []
        self.head_sha: str | None = None

    def set_commits(self, commits: list[Commit], head_sha: str | None) -> None:
        self.beginResetModel()
        self.commits = commits
        self.rows = layout(commits)
        self.head_sha = head_sha
        self.endResetModel()

    def max_lanes(self) -> int:
        return max((r.width for r in self.rows), default=1)

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.commits)

    def columnCount(self, parent=QModelIndex()):  # noqa: N802
        return len(HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _(HEADERS[section])
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        c = self.commits[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_DESC:
                return c.subject
            if col == COL_DATE:
                return dt.datetime.fromtimestamp(c.timestamp).strftime("%d/%m/%Y %H:%M")
            if col == COL_AUTHOR:
                return f"{c.author} <{c.email}>"
            if col == COL_SHA:
                return c.short
        if role == Qt.ItemDataRole.ToolTipRole and col == COL_DESC:
            return c.subject
        if role == Qt.ItemDataRole.FontRole and c.sha == self.head_sha and col == COL_DESC:
            f = QFont()
            f.setBold(True)
            return f
        return None


class GraphDelegate(QStyledItemDelegate):
    def __init__(self, model: CommitModel, parent=None):
        super().__init__(parent)
        self.model = model

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        self.initStyleOption(option, index)
        style = option.widget.style() if option.widget else None
        if style:
            style.drawPrimitive(QStyle.PrimitiveElement.PE_PanelItemViewItem, option, painter, option.widget)
        row = self.model.rows[index.row()]
        commit = self.model.commits[index.row()]
        r = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipRect(r)

        def pt(col: int, y: float) -> QPointF:
            return QPointF(r.left() + 6 + col * LANE_W + LANE_W / 2, r.top() + y * r.height())

        for e in row.edges:
            pen = QPen(lane_color(e.color), 2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            a, b = pt(e.x1, e.y1), pt(e.x2, e.y2)
            if e.x1 == e.x2:
                painter.drawLine(a, b)
            else:
                path = QPainterPath(a)
                mid = (a.y() + b.y()) / 2
                path.cubicTo(QPointF(a.x(), mid), QPointF(b.x(), mid), b)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)

        center = pt(row.column, 0.5)
        color = lane_color(row.color)
        radius = 4.5
        if commit.sha == self.model.head_sha:
            painter.setPen(QPen(color, 2.5))
            painter.setBrush(QBrush(QColor("white")))
            painter.drawEllipse(center, radius + 1, radius + 1)
        else:
            painter.setPen(QPen(color.darker(130), 1))
            painter.setBrush(QBrush(QColor("white") if row.is_merge else color))
            painter.drawEllipse(center, radius, radius)
        painter.restore()


class DescriptionDelegate(QStyledItemDelegate):
    """Draws branch/tag badges before the commit subject."""

    def __init__(self, model: CommitModel, parent=None):
        super().__init__(parent)
        self.model = model

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        commit = self.model.commits[index.row()]
        if not commit.refs:
            return super().paint(painter, option, index)
        self.initStyleOption(option, index)
        text = option.text
        option.text = ""
        style = option.widget.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fm = QFontMetrics(option.font)
        x = option.rect.left() + 4
        r = option.rect
        for ref in commit.refs:
            label, bg, fg = _badge(ref)
            w = fm.horizontalAdvance(label) + 10
            box = QRectF(x, r.top() + 3, w, r.height() - 6)
            painter.setPen(QPen(QColor(bg).darker(120), 1))
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QColor(fg))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
            x += w + 4
        painter.setFont(option.font)
        selected = option.state & QStyle.StateFlag.State_Selected
        painter.setPen(option.palette.highlightedText().color() if selected else option.palette.text().color())
        rest = QRectF(x + 2, r.top(), r.right() - x - 2, r.height())
        painter.drawText(rest, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         fm.elidedText(text, Qt.TextElideMode.ElideRight, int(rest.width())))
        painter.restore()


def _badge(ref: str) -> tuple[str, str, str]:
    if ref.startswith("HEAD -> "):
        return ref[8:], "#2b7de0", "white"
    if ref == "HEAD":
        return "HEAD", "#555555", "white"
    if ref.startswith("tag: "):
        return ref[5:], "#f2c94c", "#3b2f00"
    if "/" in ref:
        return ref, "#e3e7ee", "#2b3444"
    return ref, "#cfe3fb", "#123b6b"


class HistoryView(QWidget):
    def __init__(self, rw: "RepoWidget"):
        super().__init__()
        self.rw = rw
        self.model = CommitModel(self)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(ROW_H)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setItemDelegateForColumn(COL_GRAPH, GraphDelegate(self.model, self.table))
        self.table.setItemDelegateForColumn(COL_DESC, DescriptionDelegate(self.model, self.table))
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(COL_DESC, QHeaderView.ResizeMode.Stretch)
        hh.setHighlightSections(False)
        self.table.setColumnWidth(COL_DATE, 130)
        self.table.setColumnWidth(COL_AUTHOR, 220)
        self.table.setColumnWidth(COL_SHA, 80)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.selectionModel().currentRowChanged.connect(self._on_commit_selected)
        # Older commits are loaded when the list is scrolled to the bottom.
        self.table.verticalScrollBar().valueChanged.connect(self._maybe_load_more)
        self.table.verticalScrollBar().rangeChanged.connect(lambda *_a: self._maybe_load_more())

        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        self.files = QListWidget()
        self.files.currentItemChanged.connect(self._on_file_selected)
        self.diff = DiffView()

        left = QSplitter(Qt.Orientation.Vertical)
        left.addWidget(self.details)
        left.addWidget(self.files)
        bottom = QSplitter(Qt.Orientation.Horizontal)
        bottom.addWidget(left)
        bottom.addWidget(self.diff)
        bottom.setSizes([380, 700])
        main = QSplitter(Qt.Orientation.Vertical)
        main.addWidget(self.table)
        main.addWidget(bottom)
        main.setSizes([420, 360])

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(main)
        self._sha: str | None = None

    # -- data --------------------------------------------------------------
    def _maybe_load_more(self, *_args) -> None:
        bar = self.table.verticalScrollBar()
        if bar.signalsBlocked() or not self.isVisible() or not self.rw.has_more_history:
            return
        if bar.value() >= bar.maximum():   # at the bottom, or every row already fits
            self.rw.load_more_history()

    def load(self, commits: list[Commit], head_sha: str | None) -> None:
        keep = self._sha
        bar = self.table.verticalScrollBar()
        scroll = bar.value()
        bar.blockSignals(True)
        self.model.set_commits(commits, head_sha)
        self.table.setColumnWidth(COL_GRAPH, min(12 + self.model.max_lanes() * LANE_W, 300))
        row = next((i for i, c in enumerate(commits) if c.sha == keep), None)
        if row is None and commits:
            row = 0
        if row is not None:
            self.table.selectRow(row)
        else:
            self._sha = None
            self.details.clear()
            self.files.clear()
            self.diff.clear_diff()
        bar.setValue(scroll)   # a refresh (or loading more commits) keeps the list where it was
        bar.blockSignals(False)

    def select_sha(self, sha: str) -> None:
        for i, c in enumerate(self.model.commits):
            if c.sha == sha:
                self.table.selectRow(i)
                self.table.scrollTo(self.model.index(i, 0), QAbstractItemView.ScrollHint.PositionAtCenter)
                return

    def selected_commit(self) -> Commit | None:
        idx = self.table.currentIndex()
        return self.model.commits[idx.row()] if idx.isValid() else None

    def _on_commit_selected(self, current: QModelIndex, _prev=None) -> None:
        if not current.isValid():
            return
        c = self.model.commits[current.row()]
        same = c.sha == self._sha and self.files.count() > 0
        self._sha = c.sha
        if same:
            return
        repo = self.rw.repo
        try:
            info = repo.commit_info(c.sha)
            files = repo.commit_files(c.sha)
        except Exception as exc:  # noqa: BLE001
            self.details.setPlainText(str(exc))
            return
        self.details.setHtml(_details_html(info, c))
        self.files.clear()
        for f in files:
            item = QListWidgetItem(status_icon(f.status), f.display)
            item.setData(Qt.ItemDataRole.UserRole, f.path)
            item.setToolTip(status_label(f.status))
            self.files.addItem(item)
        if files:
            self.files.setCurrentRow(0)
        else:
            self.diff.clear_diff()

    def _on_file_selected(self, item: QListWidgetItem | None, _prev=None) -> None:
        if item is None or self._sha is None:
            self.diff.clear_diff()
            return
        try:
            self.diff.set_diff(self.rw.repo.commit_diff(self._sha, item.data(Qt.ItemDataRole.UserRole)))
        except Exception as exc:  # noqa: BLE001
            self.diff.setPlainText(str(exc))

    # -- actions -----------------------------------------------------------
    def _context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        c = self.model.commits[idx.row()]
        rw = self.rw
        branch = rw.repo.current_branch() or "HEAD"
        m = QMenu(self)
        m.addAction(_("Check out this commit…"), lambda: self._checkout_detached(c))
        m.addAction(_("New branch from here…"), lambda: rw.create_branch_dialog(start=c.sha))
        m.addAction(_("New tag here…"), lambda: self._create_tag(c))
        m.addSeparator()
        m.addAction(_("Cherry-pick"), lambda: rw.run_op(
            lambda: rw.repo.cherry_pick(c.sha), label=_("Cherry-pick"), conflicts_ok=True))
        m.addAction(_("Revert commit"), lambda: rw.run_op(
            lambda: rw.repo.revert(c.sha), label=_("Revert"), conflicts_ok=True))
        reset = m.addMenu(_("Reset '{branch}' to this commit").format(branch=branch))
        for mode, label in (("soft", _("Soft – keep all changes staged")),
                            ("mixed", _("Mixed – keep changes in the working copy")),
                            ("hard", _("Hard – discard all changes"))):
            reset.addAction(label, lambda mode=mode: self._reset(c, mode))
        m.addSeparator()
        m.addAction(_("Copy SHA"), lambda: QGuiApplication.clipboard().setText(c.sha))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _checkout_detached(self, c: Commit) -> None:
        if confirm(self, _("Check out commit"),
                   _("Check out {sha}?\nHEAD will be detached from any branch.").format(sha=c.short),
                   _("Check out"), danger=False):
            self.rw.run_op(lambda: self.rw.repo.checkout(c.sha))

    def _create_tag(self, c: Commit) -> None:
        name, ok = QInputDialog.getText(self, _("New tag"), _("Tag name for {sha}:").format(sha=c.short))
        if ok and name.strip():
            self.rw.run_op(lambda: self.rw.repo.create_tag(name.strip(), c.sha))

    def _reset(self, c: Commit, mode: str) -> None:
        if mode == "hard":
            if not confirm(self, _("Hard reset"),
                           _("Reset to {sha} and discard ALL uncommitted changes?\n"
                             "This cannot be undone.").format(sha=c.short), _("Reset")):
                return
        try:
            self.rw.repo.reset(c.sha, mode)
        except Exception as exc:  # noqa: BLE001
            show_error(self, exc)
        self.rw.refresh()


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _details_html(info: dict[str, str], c: Commit) -> str:
    parents = ", ".join(p[:7] for p in info.get("parents", "").split()) or "—"
    msg = _esc(info.get("message", "").strip()).replace("\n", "<br>")
    return (
        "<table cellspacing=2>"
        f"<tr><td><b>{_('Commit')}:</b></td><td><code>{c.sha}</code></td></tr>"
        f"<tr><td><b>{_('Parents')}:</b></td><td><code>{parents}</code></td></tr>"
        f"<tr><td><b>{_('Author')}:</b></td><td>{_esc(info['author'])} &lt;{_esc(info['author_email'])}&gt;</td></tr>"
        f"<tr><td><b>{_('Date')}:</b></td><td>{info['author_date']}</td></tr>"
        f"<tr><td><b>{_('Committer')}:</b></td><td>{_esc(info['committer'])}</td></tr>"
        "</table><hr>"
        f"<p>{msg}</p>"
    )
