# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
import re
import unittest

from caygitgui import i18n
from caygitgui.translations import TRANSLATIONS
from tests.i18n_strings import collect


class TestTranslations(unittest.TestCase):
    def test_every_string_is_translated(self):
        missing = sorted(collect() - set(TRANSLATIONS))
        self.assertEqual(missing, [], "add these to caygitgui/translations.py")

    def test_placeholders_match(self):
        for key, row in TRANSLATIONS.items():
            ph = sorted(re.findall(r"\{\w+\}", key))
            self.assertEqual(len(row), 4, key)
            for text in row:
                self.assertEqual(sorted(re.findall(r"\{\w+\}", text)), ph, f"{key!r} -> {text!r}")

    def test_switching_language(self):
        try:
            self.assertEqual(i18n.DEFAULT_LANGUAGE, "en")
            i18n.set_language("en")
            self.assertEqual(i18n._("History"), "History")
            for code, word in (("it", "Cronologia"), ("fr", "Historique"), ("es", "Historial"), ("de", "Verlauf")):
                i18n.set_language(code)
                self.assertEqual(i18n._("History"), word)
            i18n.set_language("xx")  # unknown -> English
            self.assertEqual(i18n._("History"), "History")
        finally:
            i18n.set_language("en")


if __name__ == "__main__":
    unittest.main()
