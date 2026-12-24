# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Updates: tested against a small HTTP server on this computer."""
import functools
import hashlib
import http.server
import io
import json
import os
import re
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp())  # keep the user's real settings untouched

from caygitgui import __version__, update  # noqa: E402


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def make_archive(script="echo ok > \"$HOME/installed\"\n"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in (("app/install.sh", script), ("app/caygitgui/__init__.py", "")):
            ti = tarfile.TarInfo(name)
            ti.size = len(text)
            tar.addfile(ti, io.BytesIO(text.encode()))
    return buf.getvalue()


class ServerCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.home, self.dest = (os.path.join(tmp.name, d) for d in ("srv", "home", "dest"))
        for d in (self.root, self.home, self.dest):
            os.makedirs(d)
        server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(_Quiet, directory=self.root))
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/"
        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)

    def publish(self, version="99.0.0", name="cayGitGui.tar.gz", data=None, key="linux", **changes):
        data = make_archive() if data is None else data
        with open(os.path.join(self.root, name), "wb") as f:
            f.write(data)
        entry = {"nome": name, "byte": len(data), "sha256": hashlib.sha256(data).hexdigest(), **changes}
        self.write_info({key: {"versione": version, "commit": "c", "data": "d", "file": [entry]}})

    def write_info(self, info):
        with open(os.path.join(self.root, "info.json"), "w") as f:
            f.write(info if isinstance(info, str) else json.dumps(info))


class TestUpdate(ServerCase):
    def test_versions_are_compared_as_numbers(self):
        for new, old, expected in (("1.10.0", "1.9.0", True), ("1.9.0", "1.10.0", False),
                                   ("1.0", "1.0.0", False), ("1.0.1", "1.0", True),
                                   ("2", "1.9.9", True), ("1.0-rc1", "0.1", False), ("", "0.1", False)):
            self.assertEqual(update.is_newer(new, old), expected, (new, old))

    def test_only_a_newer_version_is_offered(self):
        self.publish("1.10.0")
        self.assertEqual(update.check(self.url, "1.9.0").version, "1.10.0")
        self.assertIsNone(update.check(self.url, "1.10.0"))
        self.assertIsNone(update.check(self.url, "1.11.0"))

    def test_no_usable_answer_is_not_an_error(self):
        self.assertIsNone(update.check("http://127.0.0.1:1/"))      # nobody listening
        self.assertIsNone(update.check(self.url))                   # no info.json
        self.publish(key="android")
        self.assertIsNone(update.check(self.url))                   # no build for Linux
        for info in ("not json", [], {"linux": None}, {"linux": {"versione": 99, "file": []}},
                     {"linux": {"versione": "99.0", "file": []}}):
            self.write_info(info)
            self.assertIsNone(update.check(self.url), info)
        self.publish(nome="../evil.tar.gz")
        self.assertIsNone(update.check(self.url))

    def test_download_and_install(self):
        self.publish()
        self.assertIsNone(update.download_and_install(update.check(self.url), self.dest, self.url))
        self.assertTrue(os.path.exists(os.path.join(self.home, "installed")))
        self.assertEqual(os.listdir(self.dest), [])

    def test_bad_downloads_are_discarded(self):
        for changes in ({"sha256": "0" * 64}, {"byte": 5}, {"byte": 10 ** 6}, {"nome": "missing.tar.gz"}):
            self.publish(**changes)
            found = update.check(self.url)
            with self.assertRaises(update.UpdateError):
                update.download(found, self.dest, self.url)
            self.assertEqual(os.listdir(self.dest), [], changes)
            with self.assertRaises(update.UpdateError):
                update.download_and_install(found, self.dest, self.url)
            self.assertFalse(os.path.exists(os.path.join(self.home, "installed")))

    def test_failing_installer(self):
        self.publish(data=make_archive("echo broken; exit 3\n"))
        with self.assertRaisesRegex(update.UpdateError, "broken"):
            update.download_and_install(update.check(self.url), self.dest, self.url)

    def test_other_file_types_are_kept_for_the_user(self):
        self.publish(name="caygitgui.deb", data=b"deb")
        saved = update.download_and_install(update.check(self.url), self.dest, self.url)
        self.assertEqual(saved, os.path.join(self.dest, "caygitgui.deb"))

    def test_same_version_everywhere(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "pyproject.toml"), encoding="utf-8") as f:
            self.assertEqual(re.search(r'^version = "(.+)"', f.read(), re.M).group(1), __version__)


class TestUpdateUI(ServerCase):
    """The whole path from the main window, with the questions answered by a stand-in."""

    def setUp(self):
        super().setUp()
        from PyQt6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        from caygitgui.ui import main_window
        self.asked, self.answer = [], True
        real_check, real_install = update.check, update.download_and_install

        def ask(parent, title, text, action=None):
            self.asked.append(text)
            return self.answer

        self.restart = mock.Mock()
        for target, name, value in (
                (main_window, "ask", ask),
                (main_window, "UPDATE_RETRY_MS", 50),
                (main_window.MainWindow, "restart", self.restart),
                (update, "from_source_tree", lambda: False),
                (update, "check", mock.Mock(side_effect=lambda: real_check(self.url))),
                (update, "download_and_install", lambda u, folder: real_install(u, self.dest, self.url))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.win = main_window.MainWindow()
        self.addCleanup(self.win.deleteLater)
        self.win.show()

    def pump_until(self, condition, timeout=10.0):
        end = time.time() + timeout
        while not condition() and time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def test_update_and_restart(self):
        self.publish()
        self.win.check_updates()
        self.pump_until(lambda: self.restart.called)
        self.assertEqual(len(self.asked), 2)
        self.assertTrue(os.path.exists(os.path.join(self.home, "installed")))
        self.restart.assert_called_once_with(os.path.join(self.home, ".local/bin/caygitgui"))

    def test_refused(self):
        self.publish()
        self.answer = False
        self.win.check_updates()
        self.pump_until(lambda: self.asked)
        self.pump(0.2)
        self.assertFalse(os.path.exists(os.path.join(self.home, "installed")))
        self.assertEqual(update.check.call_count, 1)

    def test_no_server_is_silent(self):
        self.win.check_updates()
        self.pump_until(lambda: update.check.called)
        self.pump(0.2)
        self.assertEqual(self.asked, [])

    def test_failure_is_retried_once(self):
        self.publish(sha256="0" * 64)
        self.win.check_updates()
        self.pump_until(lambda: update.check.call_count == 2)
        self.pump(0.5)
        self.assertEqual(update.check.call_count, 2)
        self.assertFalse(self.restart.called)


if __name__ == "__main__":
    unittest.main()
