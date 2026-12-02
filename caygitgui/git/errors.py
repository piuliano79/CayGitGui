# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Plain-language explanations of common git errors.

git runs with LC_ALL=C (its messages are parsed), so its errors are in English.
:func:`explain` recognizes the frequent ones and returns a short, translated
explanation with what to do; the original git text is still shown under it.
Named groups of a pattern fill the ``{placeholders}`` of its explanation.
"""
from __future__ import annotations

import re

from ..i18n import _

EXPLANATIONS: list[tuple[str, str]] = [
    (r"Your local changes to the following files would be overwritten",
     "You have uncommitted changes to files that this operation would change. Commit them, "
     "stash them (Stash button) or discard them, then try again."),
    (r"untracked working tree files would be (?:overwritten|removed)",
     "Some untracked files have the same name as files that this operation would create. "
     "Move them away, delete them or add them to the repository, then try again."),
    (r"\[rejected\].*\((?:fetch first|non-fast-forward)\)|Updates were rejected because",
     "The remote branch has commits that you do not have yet. Pull first, then push again."),
    (r"\[rejected\].*\(stale info\)|\(stale info\)",
     "The remote branch changed since your last fetch. Fetch, check the new commits, then push again."),
    (r"Could not resolve host|Could not resolve hostname|Temporary failure in name resolution",
     "The server could not be reached: check your internet connection and the remote address."),
    (r"Connection timed out|Operation timed out|Connection refused|Network is unreachable",
     "The connection to the server failed. Check your internet connection, VPN or firewall and try again."),
    (r"Permission denied \(publickey",
     "The server refused your SSH key. Check that the key is loaded (ssh-add -l) and added to your "
     "account on the server, or that you have access to this repository."),
    (r"Host key verification failed",
     "The identity of the SSH server could not be verified. If the server really changed, remove its "
     "old line from ~/.ssh/known_hosts and try again."),
    (r"Repository not found|repository '.*' not found|does not appear to be a git repository",
     "The repository was not found on the server: check the address, or that your account has access to it."),
    (r"Authentication failed for|could not read Username|could not read Password|"
     r"Invalid username or (?:password|token)",
     "The server did not accept your credentials. GitHub and GitLab need a personal access token "
     "instead of the account password, or you can use SSH keys."),
    (r"The requested URL returned error: 403",
     "The server refused access (403): your account or token does not have permission for this operation."),
    (r"gpg failed to sign the data|error: gpg failed|signing failed|"
     r"Couldn't load public key|failed to write commit object",
     "The commit could not be signed. Signing is enabled in your git configuration (commit.gpgsign): "
     "make sure gpg-agent can ask for the passphrase in a window (a graphical pinentry such as "
     "pinentry-gnome3) and that the key exists, or turn signing off for this repository with "
     "'git config commit.gpgsign false'."),
    (r"Please tell me who you are|Author identity unknown|empty ident name",
     "git does not know your name and email yet. Set them with 'git config --global user.name \"Your Name\"' "
     "and 'git config --global user.email you@example.com'."),
    (r"nothing to commit|no changes added to commit",
     "There is nothing to commit: no changes are staged."),
    (r"(?:Unable to create|could not lock) '?(?P<lock>[^']*\.lock)'?.*File exists|"
     r"(?P<lock2>\S*index\.lock)': File exists",
     "Another git program is working on this repository, or one stopped halfway and left a lock file. "
     "If no other git program is running, delete the .lock file mentioned below and try again."),
    (r"A branch named '(?P<name>[^']+)' already exists",
     "A branch named '{name}' already exists: choose another name."),
    (r"is not a valid branch name|is not a valid ref name|not a valid branch name",
     "This is not a valid branch name: avoid spaces, '..', '~', '^', ':' and a final '/' or '.lock'."),
    (r"The branch '(?P<name>[^']+)' is not fully merged",
     "The branch '{name}' has commits that are not merged anywhere else: deleting it may lose them."),
    (r"pathspec '(?P<name>[^']+)' did not match",
     "git does not know '{name}': the file, branch or commit does not exist (maybe it was renamed "
     "or not fetched yet)."),
    (r"not something we can merge",
     "There is nothing with that name to merge: check the branch name, or fetch first."),
    (r"refusing to merge unrelated histories",
     "The two branches have no commit in common, so git refuses to merge them."),
    (r"CONFLICT|Merge conflict|could not apply|after resolving the conflicts",
     "Some files have conflicts: resolve them from the file status view, then press Continue."),
    (r"You have not concluded your merge|MERGE_HEAD exists|cherry-pick is already in progress|"
     r"rebase-merge directory|You are in the middle of",
     "A merge, rebase or cherry-pick is still in progress: finish it (Continue) or abort it first."),
    (r"There is no tracking information for the current branch",
     "This branch is not linked to a remote branch: push it first, or link it to an existing remote branch."),
    (r"You are not currently on a branch|HEAD detached",
     "You are not on a branch (detached HEAD): check out a branch first."),
    (r"this exceeds GitHub's file size limit|exceeds .* file size limit|"
     r"GH001: Large files detected",
     "A file is too large for the server. Remove it from the commits, or track it with Git LFS."),
    (r"git-lfs filter-process: git-lfs: command not found|git-lfs: command not found|"
     r"This repository is configured for Git LFS but 'git-lfs' was not found",
     "This repository uses Git LFS, but git-lfs is not installed: install it "
     "(sudo apt install git-lfs) and run 'git lfs install' once."),
    (r"fatal: not a git repository",
     "This folder is not a git repository (or it was moved or deleted)."),
    (r"No space left on device",
     "The disk is full: free some space and try again."),
]

_COMPILED = [(re.compile(p, re.IGNORECASE | re.DOTALL), e) for p, e in EXPLANATIONS]


def explain(text: str) -> str | None:
    """Translated explanation for a git error message, or None if it is not a known one."""
    if not text:
        return None
    for rx, expl in _COMPILED:
        m = rx.search(text)
        if m:
            groups = {k: v for k, v in m.groupdict().items() if v}
            try:
                return _(expl).format(**groups)
            except (KeyError, IndexError):
                return _(expl)
    return None
