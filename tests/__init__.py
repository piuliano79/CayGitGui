# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Test package. Every test runs git with a clean configuration.

The tests must behave the same on every computer, so git ignores the global
(~/.gitconfig, ~/.config/git/config) and system configuration of whoever runs
them: settings such as commit.gpgsign, core.hooksPath or init.defaultBranch
would otherwise make commits fail or change branch names.
"""
import os
import tempfile

_empty = tempfile.NamedTemporaryFile(prefix="caygitgui-test-gitconfig-", delete=False)
_empty.close()
os.environ["GIT_CONFIG_GLOBAL"] = _empty.name
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
for _key in [k for k in os.environ if k.startswith("GIT_CONFIG_KEY_") or k.startswith("GIT_CONFIG_VALUE_")]:
    del os.environ[_key]
os.environ.pop("GIT_CONFIG_COUNT", None)
