# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""UI smoke test: opens the main window offscreen on a sample repository."""
import os
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_cfg = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = _cfg  # keep the user's real settings untouched

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

from caygitgui import i18n  # noqa: E402
from caygitgui.ui import file_list, main_window, sidebar  # noqa: E402
from caygitgui.ui.main_window import MainWindow  # noqa: E402
from caygitgui.ui.repo_widget import RepoWidget  # noqa: E402

LANG = os.environ.get("TEST_LANG", "en")
confirm_orig = main_window.confirm
file_list_confirm_orig = file_list.confirm
sidebar_confirm_orig = sidebar.confirm


class _Confirm:
    """Stands in for the confirmation dialog and records what was asked."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def __call__(self, parent, title, text, action=None, danger=True):
        self.calls.append((title, text))
        return self.answer


def wait_idle(rw, timeout=10.0):
    """Operations run on a worker thread: wait for the current one to finish."""
    import time
    end = time.time() + timeout
    app.processEvents()
    while rw.busy and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


def sh(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def write(path, text, mode="w"):
    with open(path, mode) as f:
        f.write(text)


def make_sample(path):
    sh(path, "init", "-q", "-b", "main")
    sh(path, "config", "user.name", "Test")
    sh(path, "config", "user.email", "t@example.com")
    for i in range(3):
        write(os.path.join(path, "a.txt"), f"riga {i}\n", "a")
        sh(path, "add", ".")
        sh(path, "commit", "-qm", f"commit {i}")
    sh(path, "checkout", "-q", "-b", "feature/login")
    write(os.path.join(path, "b.txt"), "b\n")
    sh(path, "add", ".")
    sh(path, "commit", "-qm", "work on feature")
    sh(path, "checkout", "-q", "main")
    write(os.path.join(path, "c.txt"), "c\n")
    sh(path, "add", ".")
    sh(path, "commit", "-qm", "work on main")
    sh(path, "merge", "-q", "--no-ff", "-m", "Merge feature", "feature/login")
    sh(path, "tag", "v1.0")
    write(os.path.join(path, "a.txt"), "uncommitted\n", "a")
    for n in ("n1.txt", "n2.txt", "n3.txt"):
        write(os.path.join(path, n), "new\n")


def sidebar_texts(rw):
    out = []

    def walk(item):
        out.append(item.text(0))
        for i in range(item.childCount()):
            walk(item.child(i))
    for i in range(rw.sidebar.tree.topLevelItemCount()):
        walk(rw.sidebar.tree.topLevelItem(i))
    return out


class TestUI(unittest.TestCase):
    def setUp(self):
        i18n.set_language(LANG)

    def tearDown(self):
        i18n.set_language("en")

    def test_open_repo_and_views(self):
        with tempfile.TemporaryDirectory() as path:
            make_sample(path)
            win = MainWindow()
            win.open_repo(path)
            rw = win.current_rw()
            self.assertIsInstance(rw, RepoWidget)
            self.assertEqual(rw.changes, 4)
            self.assertIs(rw.stack.currentWidget(), rw.status_view)
            sv = rw.status_view
            self.assertEqual(sv.unstaged.count(), 4)

            # Space stages every selected file
            sv.unstaged.item(1).setSelected(True)
            sv.unstaged.item(2).setSelected(True)
            sv.unstaged.setFocus()
            QTest.keyClick(sv.unstaged, Qt.Key.Key_Space)
            self.assertEqual(sv.staged.count(), 2)
            self.assertEqual(sv.unstaged.count(), 2)
            # the next file is selected, so Space again keeps going
            self.assertEqual(len(sv.unstaged.selectedItems()), 1)
            QTest.keyClick(sv.unstaged, Qt.Key.Key_Space)
            self.assertEqual(sv.staged.count(), 3)
            # and Space in the staged list unstages
            sv.staged.selectAll()
            QTest.keyClick(sv.staged, Qt.Key.Key_Space)
            self.assertEqual(sv.staged.count(), 0)
            self.assertEqual(sv.unstaged.count(), 4)

            # discard asks first; saying no keeps the file
            no = _Confirm(False)
            file_list.confirm = no
            sv.discard([c for c in sv.status.unstaged if c.path == "n1.txt"])
            self.assertEqual(len(no.calls), 1)
            self.assertTrue(os.path.exists(os.path.join(path, "n1.txt")))
            yes = _Confirm(True)
            file_list.confirm = yes
            sv.discard([c for c in sv.status.unstaged if c.path == "n1.txt"])
            self.assertFalse(os.path.exists(os.path.join(path, "n1.txt")))

            sv.stage_all()
            sv.message.setPlainText("commit from the GUI")
            sv.commit()
            wait_idle(rw)
            self.assertEqual(rw.changes, 0)
            self.assertEqual(sv.message.toPlainText(), "")

            # history
            rw.show_view("history")
            hv = rw.history_view
            self.assertEqual(hv.model.commits[0].subject, "commit from the GUI")
            self.assertGreaterEqual(hv.model.max_lanes(), 2)
            merge_row = next(i for i, c in enumerate(hv.model.commits) if c.subject == "Merge feature")
            hv.table.selectRow(merge_row)
            self.assertIn("Merge feature", hv.details.toPlainText())

            # sidebar: "feature/login" sits in a "feature" folder; tag listed; filter works
            texts = sidebar_texts(rw)
            self.assertIn("main", texts)
            self.assertIn("feature", texts)
            self.assertIn("login", texts)
            self.assertIn("v1.0", texts)
            rw.sidebar.filter.setText("login")
            tag_item = next(it for it in rw.sidebar.tree.findItems("v1.0", Qt.MatchFlag.MatchRecursive))
            self.assertTrue(tag_item.isHidden())
            rw.sidebar.filter.clear()
            self.assertFalse(tag_item.isHidden())

            # deleting a tag asks first
            no = _Confirm(False)
            sidebar.confirm = no
            ref = next(r for r in rw.repo.refs() if r.name == "v1.0")
            rw.sidebar._delete_tag(ref)
            wait_idle(rw)
            self.assertEqual(len(no.calls), 1)
            self.assertIn("v1.0", [r.name for r in rw.repo.refs()])
            sidebar.confirm = _Confirm(True)
            rw.sidebar._delete_tag(ref)
            wait_idle(rw)
            self.assertNotIn("v1.0", [r.name for r in rw.repo.refs()])

            hv.table.selectRow(0)
            win.resize(1300, 800)
            win.show()
            app.processEvents()
            out = os.environ.get("SCREENSHOT")
            if out:
                win.grab().save(out)
            if os.environ.get("SCREENSHOT_STATUS"):
                rw.show_view("status")
                app.processEvents()
                win.grab().save(os.environ["SCREENSHOT_STATUS"])

            # removing the repo from the list: asks, closes its tab, resets the title
            self.assertIn(rw.repo.name, win.windowTitle())
            main_window.confirm = _Confirm(False)
            win.remove_bookmark(rw.repo.path)
            self.assertIn(rw.repo.path, win.bookmarks)
            main_window.confirm = _Confirm(True)
            win.remove_bookmark(rw.repo.path)
            self.assertNotIn(rw.repo.path, win.bookmarks)
            self.assertIsNone(win.current_rw())
            self.assertEqual(win.windowTitle(), "cayGitGui")
            win.close()


def make_conflict(path):
    sh(path, "init", "-q", "-b", "main")
    sh(path, "config", "user.name", "Test")
    sh(path, "config", "user.email", "t@example.com")
    write(os.path.join(path, "f.txt"), "base\n")
    sh(path, "add", ".")
    sh(path, "commit", "-qm", "base")
    sh(path, "checkout", "-q", "-b", "other")
    write(os.path.join(path, "f.txt"), "theirs\n")
    sh(path, "commit", "-qam", "other")
    sh(path, "checkout", "-q", "main")
    write(os.path.join(path, "f.txt"), "mine\n")
    sh(path, "commit", "-qam", "main")


def pump(seconds):
    import time
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


class TestFeatures(unittest.TestCase):
    """The features added on top of the basic views, one test each."""

    def setUp(self):
        i18n.set_language("en")
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.path)
        self.win = MainWindow()
        self.win.bookmarks = []

    def tearDown(self):
        for i in range(self.win.tabs.count()):
            w = self.win.tabs.widget(i)
            if isinstance(w, RepoWidget):
                wait_idle(w)
        self.win.close()
        self.tmp.cleanup()
        main_window.confirm = confirm_orig
        file_list.confirm = file_list_confirm_orig
        sidebar.confirm = sidebar_confirm_orig

    def test_bookmarks_click_highlight_reorder_drop_locate(self):
        others = []
        for name in ("b", "c"):
            p = os.path.join(self.tmp.name, name)
            os.makedirs(p)
            sh(p, "init", "-q")
            others.append(p)
        make_sample(self.path)
        for p in (self.path, *others):
            self.win.add_bookmark(p)
        lst = self.win.bookmarks_panel.list
        paths = lambda: [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())]
        # a single click opens the repository and highlights its row
        lst.itemClicked.emit(lst.item(1))
        self.assertEqual(self.win.current_rw().repo.path, others[0])
        self.assertEqual(lst.currentItem().data(Qt.ItemDataRole.UserRole), others[0])
        self.assertTrue(lst.currentItem().font().bold())
        # drag to reorder: the order is saved
        lst.insertItem(0, lst.takeItem(2))
        lst.reordered.emit()
        self.assertEqual(self.win.bookmarks, [others[1], self.path, others[0]])
        self.assertEqual(main_window.app_settings().value("bookmarks"), self.win.bookmarks)
        # a folder dropped from the file manager is added and opened
        from PyQt6.QtCore import QMimeData, QPointF, QUrl
        from PyQt6.QtGui import QDropEvent
        dropped = os.path.join(self.tmp.name, "d")
        os.makedirs(dropped)
        sh(dropped, "init", "-q")
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(dropped)])
        lst.dropEvent(QDropEvent(QPointF(2, 2), Qt.DropAction.CopyAction, md, Qt.MouseButton.LeftButton,
                                 Qt.KeyboardModifier.NoModifier))
        self.assertIn(dropped, paths())
        self.assertEqual(self.win.current_rw().repo.path, dropped)
        # a moved folder can be located again, keeping its place in the list
        moved = others[1] + "-moved"
        os.rename(others[1], moved)
        orig = main_window.QFileDialog.getExistingDirectory
        main_window.QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: moved)
        try:
            self.win.locate_bookmark(others[1])
        finally:
            main_window.QFileDialog.getExistingDirectory = orig
        self.assertEqual(self.win.bookmarks[0], moved)
        self.assertNotIn(others[1], self.win.bookmarks)

    def test_branch_click_keeps_view_and_remotes_are_open(self):
        make_sample(self.path)
        sh(self.path, "update-ref", "refs/remotes/origin/main", "HEAD")
        sh(self.path, "update-ref", "refs/remotes/origin/feature/login", "feature/login")
        sh(self.path, "remote", "add", "origin", "https://example.invalid/r.git")
        self.win.open_repo(self.path)
        rw = self.win.current_rw()
        rw.refresh()
        self.assertIs(rw.stack.currentWidget(), rw.status_view)
        item = rw.sidebar.tree.findItems("main", Qt.MatchFlag.MatchRecursive)[0]
        rw.sidebar._clicked(item, 0)
        self.assertIs(rw.stack.currentWidget(), rw.status_view)
        origin = rw.sidebar.tree.findItems("origin", Qt.MatchFlag.MatchRecursive)[0]
        self.assertTrue(origin.isExpanded())
        self.assertEqual(origin.data(0, sidebar.ROLE_BADGES)[0][0], "2")

    def test_gitignore_menu(self):
        make_sample(self.path)
        self.win.open_repo(self.path)
        sv = self.win.current_rw().status_view
        sv.unstaged.clearSelection()
        for i in range(sv.unstaged.count()):
            if sv.unstaged.item(i).data(Qt.ItemDataRole.UserRole).path == "n1.txt":
                sv.unstaged.item(i).setSelected(True)
        from PyQt6.QtWidgets import QMenu
        m = QMenu()
        sv._gitignore_menu(m, sv.unstaged.selected_changes())
        sub = m.actions()[0].menu()
        labels = [a.text() for a in sub.actions()]
        self.assertEqual(labels[0], "This file (n1.txt)")
        self.assertIn("All '*.txt' files", labels)
        sub.actions()[0].trigger()
        wait_idle(self.win.current_rw())
        with open(os.path.join(self.path, ".gitignore")) as f:
            self.assertEqual(f.read(), "/n1.txt\n")
        self.assertNotIn("n1.txt", [c.path for c in sv.status.unstaged])

    def test_conflict_bar_resolve_and_continue(self):
        make_conflict(self.path)
        self.win.open_repo(self.path)
        rw = self.win.current_rw()
        rw._warn_conflicts = lambda: None   # no message box in tests
        rw.merge("other")
        wait_idle(rw)
        sv = rw.status_view
        self.assertEqual(rw.operation, "merge")
        self.assertFalse(sv.op_bar.isHidden())
        self.assertFalse(sv.op_continue.isEnabled())
        rw.repo.resolve_conflict(["f.txt"], "ours")
        rw.refresh()
        self.assertTrue(sv.op_continue.isEnabled())
        rw.continue_operation()
        wait_idle(rw)
        self.assertIsNone(rw.operation)
        self.assertTrue(sv.op_bar.isHidden())
        self.assertEqual(len(rw.repo.log()[0].parents), 2)

    def test_progress_window_shows_output_and_stops(self):
        from caygitgui.ui.common import ProgressDialog
        make_sample(self.path)
        hook = os.path.join(self.path, ".git", "hooks", "pre-commit")
        write(hook, "#!/bin/sh\necho 'hook says hi' >&2\nsleep 20\n")
        os.chmod(hook, 0o755)
        self.win.open_repo(self.path)
        rw = self.win.current_rw()
        sv = rw.status_view
        sv.stage_all()
        sv.message.setPlainText("never committed")
        sv.commit()
        pump(1.0)
        dlg = next(w for w in app.topLevelWidgets() if isinstance(w, ProgressDialog) and w.isVisible())
        self.assertTrue(rw.busy)
        self.assertIn("hook says hi", dlg.log.toPlainText())
        dlg.stop_btn.click()
        wait_idle(rw)
        self.assertFalse(rw.busy)
        self.assertFalse(dlg.running)
        self.assertEqual(sv.message.toPlainText(), "never committed")   # kept: nothing was committed
        self.assertEqual(rw.repo.log()[0].subject, "Merge feature")
        dlg.accept()

    def test_commit_and_push_use_one_window(self):
        from caygitgui.ui.common import ProgressDialog
        main_window.app_settings().setValue("progress_autoclose", False)
        try:
            bare = os.path.join(self.tmp.name, "bare.git")
            os.makedirs(bare)
            sh(bare, "init", "-q", "--bare")
            make_sample(self.path)
            sh(self.path, "remote", "add", "origin", bare)
            sh(self.path, "push", "-q", "-u", "origin", "main")
            self.win.open_repo(self.path)
            rw = self.win.current_rw()
            sv = rw.status_view
            sv.stage_all()
            wait_idle(rw)
            sv.message.setPlainText("commit and push")
            width = sv.commit_btn.minimumWidth()
            self.assertEqual(sv.commit_btn.text(), "Commit")
            sv.push_after.setChecked(True)
            self.assertEqual(sv.commit_btn.text(), "Commit and push")
            self.assertEqual(sv.commit_btn.minimumWidth(), width)
            self.assertGreaterEqual(width, sv.commit_btn.sizeHint().width())
            sv.commit()
            wait_idle(rw)
            visible = lambda: [w for w in app.topLevelWidgets()
                               if isinstance(w, ProgressDialog) and w.isVisible()]
            self.assertEqual(len(visible()), 1)
            dlg = visible()[0]
            self.assertIn("Commit and push", dlg.windowTitle())
            log = dlg.log.toPlainText()
            self.assertIn("$ git commit", log)
            self.assertIn("$ git push", log)
            self.assertEqual(sv.message.toPlainText(), "")
            self.assertEqual(rw.ahead, 0)   # pushed
            # the next operation replaces the finished window instead of stacking on it
            rw.fetch()
            wait_idle(rw)
            pump(0.1)
            self.assertEqual(len(visible()), 1)
            self.assertIn("Fetch", visible()[0].windowTitle())
            visible()[0].accept()
        finally:
            main_window.app_settings().setValue("progress_autoclose", True)

    def test_automatic_refresh(self):
        make_sample(self.path)
        self.win.open_repo(self.path)
        self.win.show()
        rw = self.win.current_rw()
        rw._watch.setInterval(100)
        before = rw.changes
        write(os.path.join(self.path, "outside.txt"), "x\n")
        pump(1.0)
        self.assertEqual(rw.changes, before + 1)

    def test_submodules_and_lfs_in_sidebar(self):
        from caygitgui.git.repo import Repository
        sub = os.path.join(self.tmp.name, "sub")
        os.makedirs(sub)
        sh(sub, "init", "-q", "-b", "main")
        sh(sub, "-c", "user.name=T", "-c", "user.email=t@e.x", "commit", "-q", "--allow-empty", "-m", "s")
        make_sample(self.path)
        sh(self.path, "-c", "protocol.file.allow=always", "submodule", "add", "-q", sub, "libs/sub")
        write(os.path.join(self.path, ".gitattributes"), "*.bin filter=lfs diff=lfs merge=lfs -text\n")
        write(os.path.join(self.path, "big.bin"), "pointer\n")
        sh(self.path, "add", ".")
        sh(self.path, "commit", "-qm", "sub and lfs")
        self.win.open_repo(self.path)
        rw = self.win.current_rw()
        item = rw.sidebar.tree.findItems("libs/sub", Qt.MatchFlag.MatchRecursive)[0]
        self.assertEqual(item.data(0, sidebar.ROLE_DATA).state, "ok")
        texts = sidebar_texts(rw)
        if Repository.lfs_installed():
            self.assertIn("1 files stored in Git LFS", texts)
        else:
            self.assertIn("git-lfs is not installed", texts)


if __name__ == "__main__":
    unittest.main()
