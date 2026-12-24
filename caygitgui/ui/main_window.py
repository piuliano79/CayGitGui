# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Main window: repository bookmarks, tabs (one per repository), toolbar, menus."""
from __future__ import annotations

import os
import sys

from PyQt6.QtCore import QEvent, QProcess, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QProgressBar, QPushButton, QStyle, QTabWidget, QToolBar, QToolButton,
    QVBoxLayout, QWidget,
)

from .. import APP_NAME, DONATE_URL, __version__, update
from ..git.repo import GitCancelled, GitError, Repository, clone_repo, init_repo
from ..i18n import LANGUAGES, _, current_language
from .common import ask, confirm, run_async, run_operation, show_error
from .icons import BLUE, app_pixmap, icon
from .repo_widget import RepoWidget


def _theme_icon(names: str, fallback: QStyle.StandardPixmap, style: QStyle) -> QIcon:
    for name in names.split():
        ic = QIcon.fromTheme(name)
        # Skip "emblem"-style icons that only exist tiny: they look like a dot in a toolbar.
        if not ic.isNull() and any(16 <= sz.width() <= 64 for sz in ic.availableSizes()):
            return ic
    return style.standardIcon(fallback)


class _TabCorner(QWidget):
    """Holds the "+" button next to the tabs. As tall as the tab bar, with the button
    centered on it: Qt otherwise gives a corner widget its own small height and puts it low."""

    def __init__(self, tabs: QTabWidget, button: QToolButton):
        super().__init__()
        self.tabs = tabs
        h = QHBoxLayout(self)
        h.setContentsMargins(4, 0, 2, 0)
        h.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(hint.width(), max(hint.height(), self.tabs.tabBar().sizeHint().height()))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()


class _DockTitle(QWidget):
    """Title bar of the side panel with buttons big enough to see and hit
    (the default float / close buttons are tiny in many themes)."""

    def __init__(self, dock: QDockWidget, title: str):
        super().__init__(dock)
        self.dock = dock
        label = QLabel(title)
        f = label.font()
        f.setBold(True)
        label.setFont(f)
        h = QHBoxLayout(self)
        h.setContentsMargins(6, 2, 2, 2)
        h.setSpacing(2)
        h.addWidget(label)
        h.addStretch()
        for name, tip, slot in (("float", _("Detach / attach the panel"), self._toggle_float),
                                ("close", _("Hide the panel (View menu to show it again)"), dock.close)):
            b = QToolButton()
            b.setIcon(icon(name))
            b.setIconSize(QSize(18, 18))
            b.setAutoRaise(True)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            h.addWidget(b)

    def _toggle_float(self) -> None:
        self.dock.setFloating(not self.dock.isFloating())


# A failed update is tried again once after this time, then at the next start.
UPDATE_RETRY_MS = 10 * 60 * 1000


def app_settings() -> QSettings:
    return QSettings(APP_NAME, APP_NAME)


class _BookmarkList(QListWidget):
    """Repository list: drag a row to reorder, drop folders from the file manager to add them."""
    reordered = pyqtSignal()
    folders_dropped = pyqtSignal(list)

    def __init__(self):
        super().__init__()
        self.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setAcceptDrops(True)

    @staticmethod
    def _folders(event) -> list[str]:
        md = event.mimeData()
        if event.source() is not None or not md.hasUrls():
            return []
        return [u.toLocalFile() for u in md.urls() if u.isLocalFile() and os.path.isdir(u.toLocalFile())]

    def dragEnterEvent(self, event):  # noqa: N802
        if self._folders(event):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):  # noqa: N802
        if self._folders(event):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):  # noqa: N802
        folders = self._folders(event)
        if folders:
            event.acceptProposedAction()
            self.folders_dropped.emit(folders)
            return
        super().dropEvent(event)
        self.reordered.emit()


class BookmarksPanel(QWidget):
    """List of known repositories."""

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.list = _BookmarkList()
        self.list.reordered.connect(self._save_order)
        self.list.folders_dropped.connect(lambda paths: [win.open_repo(p) for p in paths])
        self.list.setToolTip(_("Drag a repository to reorder the list, or drop a folder here to add it."))
        self.list.setIconSize(QSize(20, 20))
        self.list.setStyleSheet(
            "QListWidget::item { padding: 3px 2px; border-radius: 4px; }"
            "QListWidget::item:hover:!selected { background: rgba(37, 99, 235, 0.10); }"
            "QListWidget::item:selected { background: #2563eb; color: white; }")
        self.current: str | None = None
        # A single click opens (or switches to) the repository; Enter works too.
        self.list.itemClicked.connect(self._open_item)
        self.list.itemActivated.connect(self._open_item)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText(_("Search…"))
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.reload)

        add = QPushButton(_("Add"))
        add.setToolTip(_("Add an existing repository"))
        add.clicked.connect(win.open_dialog)
        clone = QPushButton(_("Clone"))
        clone.clicked.connect(win.clone_dialog)
        new = QPushButton(_("Create"))
        new.setToolTip(_("Create a new local repository"))
        new.clicked.connect(win.init_dialog)
        h = QHBoxLayout()
        for b in (add, clone, new):
            h.addWidget(b)
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        v.addWidget(self.filter)
        v.addWidget(self.list)
        v.addLayout(h)
        self.reload()

    def reload(self) -> None:
        text = self.filter.text().lower()
        # Reordering a filtered (partial) list would lose the hidden rows' positions.
        self.list.setDragEnabled(not text)
        self.list.clear()
        for path in self.win.bookmarks:
            name = os.path.basename(path.rstrip("/"))
            if text and text not in name.lower() and text not in path.lower():
                continue
            it = QListWidgetItem(icon("repo", BLUE), f"{name}\n{path}")
            it.setData(Qt.ItemDataRole.UserRole, path)
            it.setToolTip(path)
            if not os.path.isdir(path):
                it.setForeground(Qt.GlobalColor.gray)
                it.setToolTip(path + "\n" + _("Folder not found"))
            self.list.addItem(it)
        self.mark_current(self.current)

    def _save_order(self) -> None:
        order = [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
        if sorted(order) == sorted(self.win.bookmarks):
            self.win.set_bookmark_order(order)
        self.mark_current(self.current)

    def _open_item(self, it: QListWidgetItem) -> None:
        path = it.data(Qt.ItemDataRole.UserRole)
        if not os.path.isdir(path):
            self.win.locate_bookmark(path, ask_first=True)
            return
        self.win.open_repo(path)

    def mark_current(self, path: str | None) -> None:
        """Highlight the repository shown in the current tab (colored, bold row)."""
        self.current = path
        self.list.blockSignals(True)
        self.list.clearSelection()
        for i in range(self.list.count()):
            it = self.list.item(i)
            is_current = it.data(Qt.ItemDataRole.UserRole) == path
            f = it.font()
            f.setBold(is_current)
            it.setFont(f)
            if is_current:
                self.list.setCurrentItem(it)
                self.list.scrollToItem(it)
        self.list.blockSignals(False)

    def _menu(self, pos) -> None:
        it = self.list.itemAt(pos)
        if not it:
            return
        path = it.data(Qt.ItemDataRole.UserRole)
        m = QMenu(self)
        if os.path.isdir(path):
            m.addAction(_("Open"), lambda: self.win.open_repo(path))
        m.addAction(_("Locate…"), lambda: self.win.locate_bookmark(path))
        m.addSeparator()
        m.addAction(_("Remove from list…"), lambda: self.win.remove_bookmark(path))
        m.exec(self.list.viewport().mapToGlobal(pos))


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(_("Settings"))
        self.setMinimumWidth(380)
        self.language = QComboBox()
        for code, name in LANGUAGES.items():
            self.language.addItem(name, code)
        self.language.setCurrentIndex(self.language.findData(current_language()))
        form = QFormLayout(self)
        form.addRow(_("Language:"), self.language)
        note = QLabel(_("A language change takes effect after a restart."))
        note.setStyleSheet("color: gray")
        form.addRow(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(app_pixmap(256)))
        self.resize(1360, 860)
        self.settings = app_settings()
        self.bookmarks: list[str] = [p for p in (self.settings.value("bookmarks", [], list) or []) if p]

        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        plus = QToolButton()
        plus.setIcon(icon("plus"))
        plus.setIconSize(QSize(16, 16))
        plus.setAutoRaise(True)
        plus.setToolTip(_("Open a repository"))
        plus.clicked.connect(self.open_dialog)
        plus.setFixedSize(26, 26)
        self.tabs.setCornerWidget(_TabCorner(self.tabs, plus), Qt.Corner.TopLeftCorner)
        self.welcome = self._welcome_widget()
        self.tabs.addTab(self.welcome, _("Welcome"))

        self.setCentralWidget(self.tabs)
        self.bookmarks_panel = BookmarksPanel(self)
        dock = QDockWidget(_("Repositories"), self)
        dock.setObjectName("bookmarks")
        dock.setWidget(self.bookmarks_panel)
        dock.setTitleBarWidget(_DockTitle(dock, _("Repositories")))
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        self.bookmarks_dock = dock

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(160)
        self.progress.hide()
        self.statusBar().addPermanentWidget(self.progress)

        self._build_actions()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        state = self.settings.value("state")
        if state is not None:
            self.restoreState(state)
        for path in self.settings.value("open_tabs", [], list) or []:
            if os.path.isdir(path):
                self.open_repo(path, quiet=True)
        self._on_tab_changed(self.tabs.currentIndex())

    # -- UI construction ---------------------------------------------------
    def _welcome_widget(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addStretch()
        logo = QLabel()
        logo.setPixmap(app_pixmap(96))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(logo)
        title = QLabel("<h1>{}</h1><p>{}</p><p>{}</p>".format(
            APP_NAME, _("A graphical Git client for Linux."),
            _("Open a repository from the list on the left, add an existing one, "
              "clone one or create a new one.")))
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setWordWrap(True)
        v.addWidget(title)
        h = QHBoxLayout()
        h.addStretch()
        for text, slot in ((_("Open repository…"), self.open_dialog), (_("Clone…"), self.clone_dialog),
                           (_("Create new…"), self.init_dialog)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            h.addWidget(b)
        h.addStretch()
        v.addLayout(h)
        v.addStretch()
        return w

    def _build_actions(self) -> None:
        st = self.style()
        SP = QStyle.StandardPixmap

        def act(text, slot, ic=None, shortcut=None, tip=None):
            a = QAction(text, self)
            if isinstance(ic, QIcon):
                a.setIcon(ic)
            elif ic:
                a.setIcon(_theme_icon(ic[0], ic[1], st))
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if tip:
                a.setToolTip(tip)
            a.triggered.connect(slot)
            return a

        self.a_commit = act(_("Commit"), lambda: self._rw_call(lambda rw: rw.show_view("status")),
                            ("document-save vcs-commit", SP.SP_DialogSaveButton), "Ctrl+Return",
                            _("Show changed files and commit"))
        self.a_pull = act(_("Pull"), lambda: self._rw_call(lambda rw: rw.pull()),
                          ("go-down vcs-pull", SP.SP_ArrowDown), "Ctrl+Shift+L")
        self.a_push = act(_("Push"), lambda: self._rw_call(lambda rw: rw.push()),
                          ("go-up vcs-push", SP.SP_ArrowUp), "Ctrl+Shift+P")
        self.a_fetch = act(_("Fetch"), lambda: self._rw_call(lambda rw: rw.fetch()),
                           icon("fetch"), "Ctrl+Shift+F")
        self.a_branch = act(_("Branch"), lambda: self._rw_call(lambda rw: rw.create_branch_dialog()),
                            ("vcs-branch list-add", SP.SP_FileDialogNewFolder), "Ctrl+B")
        self.a_merge = act(_("Merge"), lambda: self._rw_call(lambda rw: rw.merge()),
                           ("vcs-merge merge", SP.SP_ArrowRight), "Ctrl+M")
        self.a_stash = act(_("Stash"), lambda: self._rw_call(lambda rw: rw.stash_dialog()),
                           ("archive-insert folder-download", SP.SP_DirClosedIcon), "Ctrl+Shift+S")
        self.a_refresh = act(_("Refresh"), lambda: self._rw_call(lambda rw: rw.refresh()),
                             ("view-refresh", SP.SP_BrowserReload), "F5")
        self.a_terminal = act(_("Terminal"), lambda: self._rw_call(lambda rw: rw.open_terminal()),
                              ("utilities-terminal", SP.SP_ComputerIcon), "Ctrl+Alt+T")
        self.a_explorer = act(_("Explore"), lambda: self._rw_call(lambda rw: rw.open_path()),
                              ("folder-open system-file-manager", SP.SP_DirOpenIcon))
        self.repo_actions = [self.a_commit, self.a_pull, self.a_push, self.a_fetch, self.a_branch,
                             self.a_merge, self.a_stash, self.a_refresh, self.a_terminal, self.a_explorer]

        tb = QToolBar(_("Toolbar"))
        tb.setObjectName("toolbar")
        tb.setIconSize(QSize(24, 24))
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        for a in (self.a_commit, self.a_pull, self.a_push, self.a_fetch, None, self.a_branch,
                  self.a_merge, self.a_stash, None, self.a_refresh, self.a_terminal, self.a_explorer):
            tb.addSeparator() if a is None else tb.addAction(a)
        self.addToolBar(tb)

        mb = self.menuBar()
        f = mb.addMenu(_("&File"))
        f.addAction(act(_("Open repository…"), self.open_dialog, shortcut="Ctrl+O"))
        f.addAction(act(_("Clone repository…"), self.clone_dialog, shortcut="Ctrl+Shift+N"))
        f.addAction(act(_("Create new repository…"), self.init_dialog, shortcut="Ctrl+N"))
        f.addSeparator()
        f.addAction(act(_("Settings…"), self.settings_dialog, shortcut="Ctrl+,"))
        f.addSeparator()
        f.addAction(act(_("Close tab"), lambda: self.close_tab(self.tabs.currentIndex()), shortcut="Ctrl+W"))
        f.addAction(act(_("Quit"), self.close, shortcut="Ctrl+Q"))

        r = mb.addMenu(_("&Repository"))
        for a in self.repo_actions:
            r.addAction(a)
        r.addSeparator()
        self.a_pull_rebase = act(_("Pull with rebase"), lambda: self._rw_call(lambda rw: rw.pull(rebase=True)))
        self.a_add_remote = act(_("Add remote…"), lambda: self._rw_call(lambda rw: rw.add_remote_dialog()))
        self.a_status = act(_("File status"), lambda: self._rw_call(lambda rw: rw.show_view("status")),
                            shortcut="Ctrl+1")
        self.a_history = act(_("History"), lambda: self._rw_call(lambda rw: rw.show_view("history")),
                             shortcut="Ctrl+2")
        for a in (self.a_pull_rebase, self.a_add_remote, self.a_status, self.a_history):
            r.addAction(a)
            self.repo_actions.append(a)

        v = mb.addMenu(_("&View"))
        v.addAction(self.bookmarks_dock.toggleViewAction())
        v.addAction(tb.toggleViewAction())

        h = mb.addMenu(_("&Help"))
        h.addAction(act(_("About"), self._about))

    # -- repository tabs -----------------------------------------------------
    def current_rw(self) -> RepoWidget | None:
        w = self.tabs.currentWidget()
        return w if isinstance(w, RepoWidget) else None

    def _rw_call(self, fn) -> None:
        rw = self.current_rw()
        if rw:
            fn(rw)

    def _tab_index_for(self, path: str) -> int:
        real = os.path.realpath(path)
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, RepoWidget) and os.path.realpath(w.repo.path) == real:
                return i
        return -1

    def open_repo(self, path: str, quiet: bool = False) -> None:
        try:
            repo = Repository(path)
        except (GitError, FileNotFoundError, NotADirectoryError) as exc:
            if not quiet:
                show_error(self, _("'{path}' is not a git repository.").format(path=path)
                           + "\n\n" + str(getattr(exc, "stderr", exc)))
            return
        idx = self._tab_index_for(repo.path)
        if idx != -1:
            self.tabs.setCurrentIndex(idx)
            return
        rw = RepoWidget(repo)
        rw.busy_changed.connect(self._on_busy)
        rw.state_changed.connect(self._update_actions)
        rw.message.connect(lambda m: self.statusBar().showMessage(m, 8000))
        if self.tabs.indexOf(self.welcome) != -1:
            self.tabs.removeTab(self.tabs.indexOf(self.welcome))
        idx = self.tabs.addTab(rw, icon("repo", BLUE), repo.name)
        self.tabs.setTabToolTip(idx, repo.path)
        self.tabs.setCurrentIndex(idx)
        self.add_bookmark(repo.path)
        self._on_tab_changed(idx)

    def close_tab(self, index: int) -> None:
        w = self.tabs.widget(index)
        if not isinstance(w, RepoWidget):
            return
        if w.busy:
            QMessageBox.information(self, APP_NAME, _("Wait for the running operation to finish."))
            return
        self.tabs.removeTab(index)
        w.deleteLater()
        if self.tabs.count() == 0:
            self.tabs.addTab(self.welcome, _("Welcome"))
        self._on_tab_changed(self.tabs.currentIndex())

    def _on_tab_changed(self, _index: int) -> None:
        rw = self.current_rw()
        if rw:
            rw.refresh()
            self.setWindowTitle(f"{rw.repo.name} — {APP_NAME}")
            self.bookmarks_panel.mark_current(rw.repo.path)
        else:
            self.bookmarks_panel.mark_current(None)
            self.setWindowTitle(APP_NAME)
            self.statusBar().clearMessage()
        self._update_actions()

    def _update_actions(self) -> None:
        rw = self.current_rw()
        network = (self.a_pull, self.a_push, self.a_fetch, self.a_pull_rebase)
        for a in self.repo_actions:
            enabled = rw is not None
            if a in network:
                enabled = enabled and not rw.busy
            a.setEnabled(enabled)
        if rw is None:
            self.a_push.setText(_("Push"))
            self.a_pull.setText(_("Pull"))
            self.a_commit.setText(_("Commit"))
            return
        self.a_push.setText(f"{_('Push')} ({rw.ahead})" if rw.ahead else _("Push"))
        self.a_pull.setText(f"{_('Pull')} ({rw.behind})" if rw.behind else _("Pull"))
        self.a_commit.setText(f"{_('Commit')} ({rw.changes})" if rw.changes else _("Commit"))
        branch = rw.repo.current_branch()
        self.statusBar().showMessage("{}   ·   {}".format(
            rw.repo.path, _("branch: {name}").format(name=branch) if branch else _("detached HEAD")))

    def _on_busy(self, busy: bool, msg: str) -> None:
        self.progress.setVisible(busy)
        self.statusBar().showMessage(msg, 0 if busy else 6000)
        self._update_actions()

    # -- bookmarks ---------------------------------------------------------
    def add_bookmark(self, path: str) -> None:
        path = os.path.abspath(path)
        if path not in self.bookmarks:
            self.bookmarks.append(path)   # at the end: the user may have ordered the list
            self.settings.setValue("bookmarks", self.bookmarks)
            self.bookmarks_panel.reload()

    def set_bookmark_order(self, order: list[str]) -> None:
        self.bookmarks = list(order)
        self.settings.setValue("bookmarks", self.bookmarks)

    def locate_bookmark(self, old: str, ask_first: bool = False) -> None:
        """The folder of a bookmark was moved or renamed: point the bookmark to its new place."""
        if ask_first:
            box = QMessageBox(QMessageBox.Icon.Question, _("Folder not found"),
                              _("The folder '{path}' does not exist any more. Was it moved or renamed?")
                              .format(path=old), parent=self)
            locate = box.addButton(_("Locate…"), QMessageBox.ButtonRole.AcceptRole)
            remove = box.addButton(_("Remove from list…"), QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(locate)
            box.exec()
            if box.clickedButton() is remove:
                self.remove_bookmark(old)
                return
            if box.clickedButton() is not locate:
                return
        start = old
        while start and not os.path.isdir(start):
            start = os.path.dirname(start)
        new = QFileDialog.getExistingDirectory(self, _("Where is '{name}' now?").format(
            name=os.path.basename(old.rstrip("/"))), start or os.path.expanduser("~"))
        if not new:
            return
        try:
            new = Repository(new).path
        except (GitError, OSError) as exc:
            show_error(self, _("'{path}' is not a git repository.").format(path=new)
                       + "\n\n" + str(getattr(exc, "stderr", exc)))
            return
        if new in self.bookmarks:
            self.bookmarks.remove(old)
        else:
            self.bookmarks[self.bookmarks.index(old)] = new
        self.settings.setValue("bookmarks", self.bookmarks)
        ssh = list(self.settings.value("ssh_over_https", [], list) or [])
        if old in ssh:
            self.settings.setValue("ssh_over_https", [new if p == old else p for p in ssh])
        self.bookmarks_panel.reload()
        self.open_repo(new)

    def remove_bookmark(self, path: str, ask_first: bool = True) -> None:
        if path not in self.bookmarks:
            return
        name = os.path.basename(path.rstrip("/"))
        if ask_first and not confirm(
                self, _("Remove repository"),
                _("Remove '{name}' from the list?\nThe folder and its files stay on disk.").format(name=name),
                _("Remove")):
            return
        idx = self._tab_index_for(path) if os.path.isdir(path) else -1
        if idx != -1:
            self.close_tab(idx)
            if self._tab_index_for(path) != -1:   # still busy: keep it listed
                return
        self.bookmarks.remove(path)
        self.settings.setValue("bookmarks", self.bookmarks)
        self.bookmarks_panel.reload()
        self._on_tab_changed(self.tabs.currentIndex())

    # -- dialogs -----------------------------------------------------------
    def open_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(self, _("Open repository"), os.path.expanduser("~"))
        if path:
            self.open_repo(path)

    def init_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(self, _("Folder for the new repository"),
                                                os.path.expanduser("~"))
        if not path:
            return
        if os.path.isdir(os.path.join(path, ".git")):
            self.open_repo(path)
            return
        try:
            init_repo(path)
        except GitError as exc:
            show_error(self, exc)
            return
        self.open_repo(path)

    def clone_dialog(self) -> None:
        dlg = CloneDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        url, dest = dlg.url.text().strip(), dlg.dest.text().strip()
        self._on_busy(True, _("Cloning {url}…").format(url=url))

        def done(repo, dlg):
            self._on_busy(False, _("Clone completed"))
            dlg.finish_ok()
            self.open_repo(repo.path)

        def failed(exc, dlg):
            self._on_busy(False, _("Clone failed"))
            if isinstance(exc, GitCancelled):
                dlg.finish_cancelled()
            else:
                dlg.finish_error(exc)

        run_operation(self, _("Clone"), lambda: clone_repo(url, dest), done, failed)

    def settings_dialog(self) -> None:
        dlg = SettingsDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        lang = dlg.language.currentData()
        if lang == current_language():
            return
        self.settings.setValue("language", lang)
        self.settings.sync()
        if ask(self, _("Settings"), _("Restart {app} now to apply the new language?").format(app=APP_NAME),
               _("Restart now")):
            self.restart()

    # -- updates -----------------------------------------------------------
    def check_updates(self, retry: bool = True) -> None:
        """Called once at start: offers a newer version, stays silent in every other case."""
        if not update.from_source_tree():
            run_async(update.check, lambda found: self._offer_update(found, retry))

    def _offer_update(self, found: update.Update | None, retry: bool) -> None:
        if found is None or not self.isVisible():
            return
        if not ask(self, _("Update available"),
                   _("{app} {new} is available (installed: {old}). Install it now?").format(
                       app=APP_NAME, new=found.version, old=__version__), _("Update")):
            return
        self._on_busy(True, _("Updating {app}…").format(app=APP_NAME))
        folder = (QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
                  or os.path.expanduser("~"))
        run_async(lambda: update.download_and_install(found, folder), self._update_done,
                  lambda exc: self._update_failed(retry))

    def _update_done(self, saved: str | None) -> None:
        if saved is not None:
            self._on_busy(False, "")
            QMessageBox.information(self, _("Update available"), _(
                "The new version was downloaded and verified, but it has to be installed by hand:\n{path}")
                .format(path=saved))
            return
        self._on_busy(False, _("Update installed"))
        if ask(self, _("Update installed"), _("Restart {app} now to use the new version?").format(app=APP_NAME),
               _("Restart now")):
            self.restart(update.launcher())

    def _update_failed(self, retry: bool) -> None:
        self._on_busy(False, _("Update failed: it will be tried again later."))
        if retry:   # reads info.json again: the build may have been replaced meanwhile
            timer = QTimer(self, singleShot=True, interval=UPDATE_RETRY_MS)
            timer.timeout.connect(lambda: self.check_updates(retry=False))
            timer.start()

    def restart(self, command: str | None = None) -> None:
        self.close()
        if self.isVisible():   # close was cancelled
            return
        if command:
            QProcess.startDetached(command, [])
        else:
            root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            QProcess.startDetached(sys.executable, ["-m", "caygitgui"], root)
        QApplication.quit()

    def _about(self) -> None:
        text = "<b>{}</b> {}<br>{}<br>{}".format(
            APP_NAME, __version__, _("A graphical Git client for Linux."),
            _("Written in Python with PyQt6."))
        text += "<br><br>© 2026 Paolo Iuliano<br>" + _(
            "Free software released under the <a href='{url}'>GNU GPL v3 or later</a>, "
            "without any warranty.").format(url="https://www.gnu.org/licenses/gpl-3.0.html")
        if DONATE_URL:
            text += "<br><br>" + _("Do you like {app}? You can support its development "
                                   "with a donation.").format(app=APP_NAME)
        box = QMessageBox(self)
        box.setWindowTitle(_("About"))
        box.setIconPixmap(app_pixmap(64))
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(text)
        coffee = None
        if DONATE_URL:
            coffee = box.addButton("☕ " + _("Buy me a coffee"), QMessageBox.ButtonRole.ActionRole)
            coffee.setToolTip(DONATE_URL)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Close))
        box.exec()
        if coffee is not None and box.clickedButton() is coffee:
            QDesktopServices.openUrl(QUrl(DONATE_URL))

    # -- window events -----------------------------------------------------
    def event(self, e: QEvent) -> bool:
        if e.type() == QEvent.Type.WindowActivate:
            rw = self.current_rw()
            if rw and not rw.busy:
                rw.refresh()
        return super().event(e)

    def closeEvent(self, e) -> None:  # noqa: N802
        if any(isinstance(self.tabs.widget(i), RepoWidget) and self.tabs.widget(i).busy
               for i in range(self.tabs.count())):
            if not confirm(self, APP_NAME, _("An operation is still running. Quit anyway?"), _("Quit")):
                e.ignore()
                return
        tabs = [self.tabs.widget(i).repo.path for i in range(self.tabs.count())
                if isinstance(self.tabs.widget(i), RepoWidget)]
        self.settings.setValue("open_tabs", tabs)
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("state", self.saveState())
        super().closeEvent(e)


class CloneDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(_("Clone repository"))
        self.setMinimumWidth(560)
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://github.com/user/project.git  |  git@host:user/project.git")
        self.parent_dir = QLineEdit(os.path.expanduser("~"))
        browse = QPushButton(_("Browse…"))
        browse.clicked.connect(self._browse)
        self.name = QLineEdit()
        self.dest = QLineEdit(readOnly=True)
        self.url.textChanged.connect(self._guess_name)
        self.parent_dir.textChanged.connect(self._update_dest)
        self.name.textChanged.connect(self._update_dest)

        row = QHBoxLayout()
        row.addWidget(self.parent_dir)
        row.addWidget(browse)
        form = QFormLayout(self)
        form.addRow(_("Source URL:"), self.url)
        form.addRow(_("Folder:"), row)
        form.addRow(_("Name:"), self.name)
        form.addRow(_("Destination:"), self.dest)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText(_("Clone"))
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, _("Destination folder"), self.parent_dir.text())
        if d:
            self.parent_dir.setText(d)

    def _guess_name(self, url: str) -> None:
        base = url.rstrip("/").split("/")[-1].split(":")[-1]
        if base.endswith(".git"):
            base = base[:-4]
        self.name.setText(base)

    def _update_dest(self) -> None:
        self.dest.setText(os.path.join(self.parent_dir.text(), self.name.text()))

    def _accept(self) -> None:
        if not self.url.text().strip() or not self.name.text().strip():
            QMessageBox.information(self, _("Clone"), _("Enter the URL and the folder name."))
            return
        if os.path.exists(self.dest.text()) and os.listdir(self.dest.text()):
            QMessageBox.warning(self, _("Clone"), _("The destination folder already exists and is not empty."))
            return
        self.accept()
