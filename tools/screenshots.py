# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Regenerate the README screenshots in docs/screenshots/.

    python3 tools/screenshots.py

Builds a small made-up repository in a temporary folder (authors, branches and
dates are fictional, so no real project ends up in the pictures), opens it in
cayGitGui off-screen and saves one PNG per view. Your settings are not touched.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "screenshots")
sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_cfg = tempfile.mkdtemp(prefix="caygitgui-shots-cfg-")
os.environ["XDG_CONFIG_HOME"] = _cfg          # keep the user's real settings untouched
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull  # and their git configuration out of the demo
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"

AUTHORS = {
    "ada": ("Ada Rossi", "ada@example.com"),
    "ben": ("Ben Carter", "ben@example.com"),
    "chloe": ("Chloé Martin", "chloe@example.com"),
}
_clock = [1_764_000_000]   # fixed dates: the pictures are the same on every run


def git(repo: str, *args: str, who: str = "ada") -> None:
    name, email = AUTHORS[who]
    _clock[0] += 5400
    date = f"{_clock[0]} +0100"
    env = dict(os.environ, GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_NAME=name,
               GIT_COMMITTER_EMAIL=email, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)


def write(repo: str, path: str, text: str) -> None:
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        f.write(text)


def commit(repo: str, files: dict[str, str], message: str, who: str = "ada") -> None:
    for path, text in files.items():
        write(repo, path, text)
    git(repo, "add", ".", who=who)
    git(repo, "commit", "-q", "-m", message, who=who)


def build_demo(base: str) -> str:
    repo = os.path.join(base, "weather-app")
    os.makedirs(repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", AUTHORS["ada"][0])
    git(repo, "config", "user.email", AUTHORS["ada"][1])
    commit(repo, {"README.md": "# Weather app\n", "app/__init__.py": ""}, "Initial project layout")
    commit(repo, {"app/forecast.py": "def forecast(city):\n    return fetch(city)\n"}, "Add forecast module")
    commit(repo, {"app/api.py": "BASE_URL = 'https://api.example.com'\n"}, "Add weather API client", "ben")
    git(repo, "tag", "-a", "v1.0", "-m", "v1.0")

    git(repo, "checkout", "-q", "-b", "feature/login")
    commit(repo, {"app/login.py": "def login(user):\n    ...\n"}, "Login form", "chloe")
    commit(repo, {"app/login.py": "def login(user, password):\n    check(user, password)\n"},
           "Check the password on login", "chloe")
    git(repo, "checkout", "-q", "main")
    commit(repo, {"app/units.py": "CELSIUS = 'C'\nFAHRENHEIT = 'F'\n"}, "Celsius / Fahrenheit setting", "ben")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge branch 'feature/login'", "feature/login", who="ada")

    git(repo, "checkout", "-q", "-b", "fix/timezone")
    commit(repo, {"app/forecast.py": "def forecast(city, tz):\n    return fetch(city, tz)\n"},
           "Use the city's time zone in forecasts", "ben")
    git(repo, "checkout", "-q", "main")
    commit(repo, {"app/cache.py": "CACHE_MINUTES = 10\n"}, "Cache API answers for 10 minutes")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge branch 'fix/timezone'", "fix/timezone", who="ben")
    git(repo, "tag", "-a", "v1.1", "-m", "v1.1")

    git(repo, "checkout", "-q", "-b", "feature/charts")
    commit(repo, {"app/charts.py": "def temperature_chart(days):\n    ...\n"}, "Temperature chart", "chloe")
    commit(repo, {"app/charts.py": "def temperature_chart(days, unit):\n    ...\n"},
           "Charts follow the unit setting", "chloe")
    git(repo, "checkout", "-q", "main")
    commit(repo, {"README.md": "# Weather app\n\nForecasts for any city.\n"}, "Describe the project", "ben")
    commit(repo, {"app/api.py": "BASE_URL = 'https://api.example.com/v2'\nTIMEOUT = 5\n"},
           "Move to API v2 with a timeout")

    # A remote that is one commit behind (so "main" shows ↑1) and has a branch of its own.
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    git(repo, "update-ref", "refs/remotes/origin/feature/charts", "feature/charts~1")
    git(repo, "update-ref", "refs/remotes/origin/release/1.x", "v1.1")
    git(repo, "remote", "add", "origin", "git@example.com:team/weather-app.git")
    git(repo, "config", "branch.main.remote", "origin")
    git(repo, "config", "branch.main.merge", "refs/heads/main")

    # A stash, then work in progress: one staged file, one modified, one new.
    write(repo, "app/theme.py", "DARK = True\n")
    git(repo, "add", "app/theme.py")
    git(repo, "stash", "push", "-q", "-m", "WIP: dark theme")
    write(repo, "app/alerts.py", "def storm_alert(city):\n    \"\"\"Warn when a storm is coming.\"\"\"\n"
          "    return forecast(city).wind_kmh > 90\n")
    git(repo, "add", "app/alerts.py")
    write(repo, "app/forecast.py",
          "from .cache import cached\n\n\n@cached\ndef forecast(city, tz):\n"
          "    \"\"\"Forecast for the next 7 days.\"\"\"\n    data = fetch(city, tz)\n"
          "    return [day for day in data if day.valid]\n")
    write(repo, "notes/todo.txt", "- weekly chart\n- dark theme\n")
    return repo


def make_side_repos(base: str) -> list[str]:
    out = []
    for name in ("notes", "website"):
        p = os.path.join(base, name)
        os.makedirs(p)
        git(p, "init", "-q", "-b", "main")
        commit(p, {"README.md": f"# {name}\n"}, "First commit")
        out.append(p)
    return out


def main() -> int:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    from caygitgui import i18n
    i18n.set_language(os.environ.get("SHOTS_LANG", "en"))
    from caygitgui.ui.main_window import MainWindow

    os.makedirs(OUT, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="caygitgui-demo-") as base:
        repo = build_demo(base)
        side = make_side_repos(base)
        win = MainWindow()
        win.bookmarks = []
        for p in (*side, repo):
            win.add_bookmark(p)
        win.resize(1400, 860)
        win.show()
        win.open_repo(repo)
        app.processEvents()

        # Show tidy, made-up paths in the repository list instead of the temp folder.
        lst = win.bookmarks_panel.list
        for i in range(lst.count()):
            it = lst.item(i)
            name = os.path.basename(it.data(Qt.ItemDataRole.UserRole))
            it.setText(f"{name}\n~/Projects/{name}")

        rw = win.current_rw()

        def tidy_status_bar():
            win.statusBar().showMessage(f"~/Projects/weather-app  ·  branch: {rw.repo.current_branch()}")

        # 1. History: the graph, a commit selected with its diff.
        rw.show_view("history")
        hv = rw.history_view
        row = next(i for i, c in enumerate(hv.model.commits) if c.subject.startswith("Use the city's"))
        hv.table.selectRow(row)
        app.processEvents()
        if hv.files.count():
            hv.files.setCurrentRow(0)
        app.processEvents()
        tidy_status_bar()
        win.grab().save(os.path.join(OUT, "history.png"))

        # 2. File status: staged / unstaged files, a diff, a commit message being written.
        rw.show_view("status")
        sv = rw.status_view
        for i in range(sv.unstaged.count()):
            if sv.unstaged.item(i).data(Qt.ItemDataRole.UserRole).path == "app/forecast.py":
                sv.unstaged.setCurrentRow(i)
        sv.message.setPlainText("Cache forecasts and skip invalid days")
        app.processEvents()
        tidy_status_bar()
        win.grab().save(os.path.join(OUT, "status.png"))
        win.close()
    print("Screenshots saved in", os.path.relpath(OUT, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
