# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""GIT_ASKPASS helper: asks for a username or password in a small dialog.

git runs ``$GIT_ASKPASS "<prompt>"`` when an HTTPS remote needs credentials
(and ssh does the same through SSH_ASKPASS for key passphrases). The answer
goes to stdout; a non-zero exit code means the user cancelled.

Run as ``python3 -m caygitgui.askpass "Username for 'https://github.com': "``.
"""
from __future__ import annotations

import atexit
import hashlib
import os
import shlex
import shutil
import stat
import sys
import tempfile

from .i18n import _, set_language

_wrapper: str | None = None


def _is_private_dir(path: str) -> bool:
    """A real directory (not a symlink), owned by us, that nobody else can read or write."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077


def _private_dir() -> str:
    """Folder for the helper script. The script is run with the user's credentials typed
    into it, so another local user must never be able to replace it: a folder that already
    exists is used only if it is ours and private (in /tmp anyone could create it first)."""
    for base in (os.environ.get("XDG_RUNTIME_DIR"), tempfile.gettempdir()):
        if not base:
            continue
        folder = os.path.join(base, f"caygitgui-{os.getuid()}")
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            pass
        except OSError:
            continue
        if _is_private_dir(folder):
            return folder
    # The usual name is taken by someone else: use a new private folder for this run.
    folder = tempfile.mkdtemp(prefix="caygitgui-")
    atexit.register(shutil.rmtree, folder, True)
    return folder


def wrapper_path() -> str:
    """Executable script to put in GIT_ASKPASS (git wants a single program path)."""
    global _wrapper
    if _wrapper and os.access(_wrapper, os.X_OK):
        return _wrapper
    folder = _private_dir()
    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # One script per copy of the program (installed / development), so that two copies
    # running at the same time never call each other's helper.
    tag = hashlib.sha1(f"{pkg_parent}\0{sys.executable}".encode()).hexdigest()[:10]
    path = os.path.join(folder, f"askpass-{tag}.sh")
    script = ("#!/bin/sh\n"
              f"PYTHONPATH={shlex.quote(pkg_parent)}${{PYTHONPATH:+:$PYTHONPATH}} "
              f"exec {shlex.quote(sys.executable)} -m caygitgui.askpass \"$@\"\n")
    tmp = path + f".{os.getpid()}"
    with open(tmp, "w") as fh:
        fh.write(script)
    os.chmod(tmp, 0o700)
    os.replace(tmp, path)
    _wrapper = path
    return path


def main(argv: list[str]) -> int:
    prompt = (argv[1] if len(argv) > 1 else "").strip()
    set_language(os.environ.get("CAYGITGUI_LANG", "en"))

    from PyQt6.QtWidgets import QApplication, QInputDialog, QLineEdit

    app = QApplication(argv[:1])
    app.setApplicationName("cayGitGui")
    lower = prompt.lower()
    # ssh asks "Are you sure you want to continue connecting (yes/no/[fingerprint])?"
    # for an unknown server: that answer is not a secret.
    secret = not (lower.startswith("username") or "yes/no" in lower)
    label = prompt
    if secret and "github.com" in lower:
        label += "\n\n" + _("GitHub does not accept your account password here: "
                            "use a personal access token.")
    dlg = QInputDialog()
    dlg.setWindowTitle(_("Authentication required"))
    dlg.setLabelText(label)
    dlg.setTextEchoMode(QLineEdit.EchoMode.Password if secret else QLineEdit.EchoMode.Normal)
    dlg.resize(440, dlg.sizeHint().height())
    if not dlg.exec():
        return 1
    sys.stdout.write(dlg.textValue() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
