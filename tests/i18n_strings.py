# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Collect every literal passed to _() in the package (used by the tests)."""
import ast
import os

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "caygitgui")


def collect() -> set[str]:
    found = set()
    for dirpath, _dirs, files in os.walk(ROOT):
        for fn in files:
            if not fn.endswith(".py") or fn == "translations.py":
                continue
            with open(os.path.join(dirpath, fn), encoding="utf-8") as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_"
                        and node.args and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)):
                    found.add(node.args[0].value)
    # strings translated indirectly through a table
    from caygitgui.ui.common import _STATUS_LABELS
    from caygitgui.ui.history import HEADERS
    found.update(_STATUS_LABELS.values())
    found.update(HEADERS)
    from caygitgui.git.errors import EXPLANATIONS
    found.update(e for _p, e in EXPLANATIONS)
    return found


if __name__ == "__main__":
    for s in sorted(collect()):
        print(repr(s))
