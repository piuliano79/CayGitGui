# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Tiny translation layer.

Source strings are English. ``_("text")`` returns the text in the current
language, looked up in :mod:`caygitgui.translations`. Strings with
placeholders use ``str.format`` names: ``_("Delete '{name}'?").format(name=x)``.
"""
from __future__ import annotations

LANGUAGES: dict[str, str] = {
    "en": "English",
    "it": "Italiano",
    "fr": "Français",
    "es": "Español",
    "de": "Deutsch",
}
DEFAULT_LANGUAGE = "en"
# Column of each language in the translations table.
_COLUMNS = {"it": 0, "fr": 1, "es": 2, "de": 3}

_current = DEFAULT_LANGUAGE


def set_language(code: str) -> None:
    global _current
    _current = code if code in LANGUAGES else DEFAULT_LANGUAGE


def current_language() -> str:
    return _current


def _(text: str) -> str:
    col = _COLUMNS.get(_current)
    if col is None:
        return text
    from .translations import TRANSLATIONS
    row = TRANSLATIONS.get(text)
    return row[col] if row else text
