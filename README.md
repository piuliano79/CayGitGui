# cayGitGui

<img src="data/caygitgui.png" width="96" align="right" alt="cayGitGui">

[![tests](https://github.com/piuliano79/CayGitGui/actions/workflows/tests.yml/badge.svg)](https://github.com/piuliano79/CayGitGui/actions/workflows/tests.yml)
[![License: GPL v3+](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)

A graphical Git client for Linux, written in Python with PyQt6.
It runs the system `git` command, so it follows your own configuration (`~/.gitconfig`, SSH keys, credential helpers).

![History view: commit graph of all branches, commit details and diff](docs/screenshots/history.png)

![File status view: staged and unstaged files, diff and commit message](docs/screenshots/status.png)

## Features

- **Multiple repositories**: a "Repositories" panel with your bookmarks (search, add existing, clone, create new) and one tab per open repository.
  A single click opens a repository, and the one shown in the current tab is highlighted. Drag rows to reorder the list, or drop a folder from the file manager to add it.
  Open tabs are restored at the next start. If a repository folder was moved or renamed, *Locate…* points the bookmark to its new place.
- **Always up to date**: changes made outside the app (an editor, a terminal) appear by themselves within a few seconds.
- **History**: commit graph of all branches, branch/tag badges, commit details, changed files and diff.
  Older commits load automatically as you scroll to the bottom.
  Context menu: checkout, new branch/tag, cherry-pick, revert, reset (soft/mixed/hard), copy SHA.
- **File status**: staged / unstaged files and a colored diff. Stage or unstage the selected files with the
  **space bar** or a double click, and stage single hunks (right-click in the diff). You can also discard changes,
  add untracked files to `.gitignore` (right-click), and commit with amend and an immediate push.
- **Merge conflicts**: while a merge, rebase, cherry-pick or revert is in progress, a bar above the files shows what is left to do,
  with **Continue** and **Abort** buttons. Right-click a conflicted file to keep your version or the incoming one,
  or edit it and mark it as resolved.
- **Sidebar**: Workspace, branches (grouped in `feature/…` folders, with ↑ to push / ↓ to pull badges),
  tags, remotes (with their remote branches) and stashes, with counters and a filter field.
  Clicking a branch selects its commit in History without leaving the current view.
- **New branch**: the name is pre-filled from the remote branch you start from (`origin/feature/x` → `feature/x`).
- **Pull without tracking info**: if the current branch is not linked to a remote branch, cayGitGui offers to
  link it to the remote branch with the same name, or to publish it with a push.
- **Authentication**:
  - HTTPS usernames, passwords and tokens are asked in a dialog and kept in memory for one hour.
    GitHub needs a personal access token instead of the account password.
  - SSH keys loaded in the agent or keyring are used without asking anything. A key with a passphrase asks for it in the same dialog.
  - **Use saved SSH keys for HTTPS remotes** (right-click a remote) makes each git call reach `https://host/…` remotes as `git@host:…`.
    It does not change `.git/config`. cayGitGui also offers it when an HTTPS login fails.
- **Submodules and Git LFS**: a "Submodules" section shows each submodule and its state (not downloaded, at another commit, conflict).
  Double-click to download or open one, or right-click → *Update*. Repositories that use Git LFS show how many files are stored there,
  with a warning if `git-lfs` is not installed.
- **Clear errors**: common git errors (push rejected, local changes in the way, SSH key refused, lock file, GPG signing…)
  are explained in your language, with what to do, above git's own message.
- **Progress window**: pull, push, fetch, commit, merge, rebase, checkout, clone… show a window with git's live output
  (progress, hook messages, errors) and a **Stop** button that ends git and anything it started (ssh, hooks).
  Every operation runs in the background, so a slow hook or a big checkout never freezes the app.
  Quick operations open the window only if they take more than a moment; it can close itself on success.
- **Confirmations**: every delete / remove / discard / abort asks first (the default button is always Cancel).
- **Languages**: English (default), Italian, French, Spanish, German — *File → Settings*.

## Requirements

- Python ≥ 3.10
- PyQt6 ≥ 6.4 — `sudo apt install python3-pyqt6`, or `pip install -r requirements.txt`
- git ≥ 2.31
- OpenSSH ≥ 8.4 for SSH remotes (passphrases are asked in a dialog)
- optional: `git-lfs`, for repositories that store large files with Git LFS

## Installation (application menu and panel)

```bash
./install.sh
```

This creates the `~/.local/bin/caygitgui` command, the icon and a `cayGitGui` entry in the application menu,
from which you can add it to your panel/dock. After changing the code, run `./install.sh` again to update.
To remove it: `./install.sh --uninstall`.

### Updates

At start, an installed copy looks for a newer build at `http://192.168.1.2:8098/CayGitGui/ultima/` (the author's build server,
reachable only from its local network or VPN) and offers to install it. If the server does not answer, the app simply starts.
The address is `UPDATE_URL` in `caygitgui/update.py`. The Linux build must be an archive (`.tar.gz`, `.zip`…) of this repository,
with `install.sh` in it; any other kind of file is downloaded and verified, but left to install by hand.
A copy run from a git checkout never looks for updates.

## Running without installing

```bash
python3 -m caygitgui [repository-path ...]
```

## Tests

```bash
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -t . -v
```

The same tests run on GitHub Actions at every push (`.github/workflows/tests.yml`).

## Contributing

Bug reports, translation fixes and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).
What changed in each version is in [CHANGELOG.md](CHANGELOG.md).

## Translations

UI strings in the code are written in English inside `_("…")`. The translations live in `caygitgui/translations.py`;
a test checks that every string is translated into all languages.

## Support

If you like cayGitGui you can [buy me a coffee](https://paypal.me/caino79) ☕ — the button is also in *Help → About*.

## License

Copyright © 2026 Paolo Iuliano.

cayGitGui is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version. It is distributed WITHOUT ANY WARRANTY. See [LICENSE](LICENSE) for the full text.
