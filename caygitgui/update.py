# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Updates from the build server on the local network. No Qt here, so it is tested on its own.

The server keeps the last successful build in one folder: ``info.json`` describes it and
the files are next to it. It is reachable only from the LAN (or a VPN), so not getting an
answer is normal and never an error.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import __version__

UPDATE_URL = "http://192.168.1.2:8098/CayGitGui/ultima/"
PLATFORM = "linux"
ARCHIVES = (".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar", ".zip")
CHECK_TIMEOUT = 3        # seconds
DOWNLOAD_TIMEOUT = 20    # seconds without receiving anything
INSTALL_TIMEOUT = 300    # seconds
MAX_INFO = 1024 * 1024   # bytes

# The server is on the local network: never go through a system proxy.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class UpdateError(Exception):
    """The update could not be downloaded or installed."""


@dataclass(frozen=True)
class Update:
    version: str
    name: str      # file name on the server
    size: int
    sha256: str


def parse_version(text: str) -> tuple[int, ...] | None:
    """"1.10.0" -> (1, 10): compared as numbers, trailing zeros ignored."""
    if not re.fullmatch(r"\d+(\.\d+)*", text, re.ASCII):
        return None
    parts = [int(p) for p in text.split(".")]
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(candidate: str, installed: str) -> bool:
    new, old = parse_version(candidate), parse_version(installed)
    return new is not None and old is not None and new > old


def from_source_tree() -> bool:
    """Running from a git checkout: it is updated with git, not from the server."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.exists(os.path.join(root, ".git"))


def _parse_file(version: str, entry: dict) -> Update:
    name, size, sha = entry["nome"], entry["byte"], entry["sha256"].lower()
    if not name or name.startswith(".") or "/" in name or "\0" in name:
        raise ValueError(f"bad file name: {name!r}")
    if not isinstance(size, int) or size <= 0 or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError(f"bad size or sha256 for {name!r}")
    return Update(version, name, size, sha)


def check(url: str = UPDATE_URL, installed: str = __version__) -> Update | None:
    """The newer version on the server, or None (also when the server gives no usable answer)."""
    try:
        with _opener.open(url + "info.json", timeout=CHECK_TIMEOUT) as r:
            info = json.loads(r.read(MAX_INFO))
        build = info[PLATFORM]
        version = build["versione"]
        if not is_newer(version, installed):
            return None
        files = [_parse_file(version, f) for f in build["file"]]
    except Exception:  # noqa: BLE001 - whatever goes wrong here, the app just starts normally
        return None
    # Prefer a file that can be installed from here.
    files.sort(key=lambda f: not f.name.lower().endswith(ARCHIVES))
    return files[0] if files else None


def download(update: Update, folder: str, url: str = UPDATE_URL) -> str:
    """Download into ``folder`` and verify size and sha256. A bad file is deleted."""
    path = os.path.join(folder, update.name)
    digest, size = hashlib.sha256(), 0
    try:
        with _opener.open(url + urllib.parse.quote(update.name), timeout=DOWNLOAD_TIMEOUT) as r, \
                open(path, "wb") as f:
            while size <= update.size and (block := r.read(256 * 1024)):
                f.write(block)
                digest.update(block)
                size += len(block)
        if size != update.size or digest.hexdigest() != update.sha256:
            raise UpdateError(f"{update.name}: size or sha256 mismatch")
    except Exception as exc:
        if os.path.exists(path):
            os.remove(path)
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError(f"{update.name}: {exc}") from exc
    return path


def _find_installer(folder: str) -> str | None:
    """``install.sh`` at the top of the archive, or inside its only folder."""
    entries = [os.path.join(folder, n) for n in os.listdir(folder)]
    roots = [folder] + (entries if len(entries) == 1 else [])
    for root in roots:
        script = os.path.join(root, "install.sh")
        if os.path.isfile(script) and os.path.isfile(os.path.join(root, "caygitgui", "__init__.py")):
            return script
    return None


def install(path: str) -> bool:
    """Run the ``install.sh`` of a downloaded archive. False: this file has no installer."""
    if not path.lower().endswith(ARCHIVES):
        return False
    with tempfile.TemporaryDirectory(prefix="caygitgui-update-") as tmp:
        try:
            # Python before 3.10.12 has no extraction filters; zip files do not take one.
            safe = hasattr(tarfile, "data_filter") and not path.lower().endswith(".zip")
            shutil.unpack_archive(path, tmp, **({"filter": "data"} if safe else {}))
            script = _find_installer(tmp)
            if script is None:
                return False
            p = subprocess.run(["bash", script], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, errors="replace",
                               timeout=INSTALL_TIMEOUT)
        except (OSError, ValueError, shutil.ReadError, subprocess.SubprocessError) as exc:
            raise UpdateError(str(exc)) from exc
    if p.returncode != 0:
        raise UpdateError(p.stdout.strip() or f"install.sh: exit code {p.returncode}")
    return True


def launcher() -> str:
    """The command created by ``install.sh``."""
    return os.path.expanduser("~/.local/bin/caygitgui")


def download_and_install(update: Update, keep_in: str, url: str = UPDATE_URL) -> str | None:
    """None when installed; otherwise the path, inside ``keep_in``, of the verified file to install by hand."""
    with tempfile.TemporaryDirectory(prefix="caygitgui-download-") as tmp:
        path = download(update, tmp, url)
        if install(path):
            return None
        try:
            os.makedirs(keep_in, exist_ok=True)
            return shutil.copy(path, keep_in)
        except OSError as exc:
            raise UpdateError(str(exc)) from exc
