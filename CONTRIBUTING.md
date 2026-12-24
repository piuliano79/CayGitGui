# Contributing to cayGitGui

Thanks for helping! Bug reports, translations fixes and pull requests are all welcome.

## Reporting a bug

Open an issue with:

- what you did, what you expected and what happened instead;
- the git error text, if any (the progress window and error dialogs let you select and copy it);
- your Linux distribution, `git --version`, `python3 --version` and the cayGitGui version (*Help → About*).

**Security problems** (for example something that could expose passwords or tokens) should not go in a public issue:
use GitHub's [private vulnerability reporting](https://github.com/piuliano79/CayGitGui/security/advisories/new) instead.

## Getting started

```bash
git clone https://github.com/piuliano79/CayGitGui.git
cd CayGitGui
sudo apt install python3-pyqt6 git     # or: pip install -r requirements.txt
python3 -m caygitgui                   # run it from the source tree
```

Requirements: Python ≥ 3.10, PyQt6 ≥ 6.4, git ≥ 2.31.

## Running the tests

```bash
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -t . -v
```

The tests create throw-away repositories in temporary folders and open the UI off-screen;
they ignore your own `~/.gitconfig`, so they behave the same on every computer.
GitHub Actions runs them on Python 3.10 and 3.12 for every push and pull request: please make sure they pass.

To check the interface in another language: `TEST_LANG=it python3 -m unittest tests.test_ui`.

## How the code is organized

| Path | What is in it |
|---|---|
| `caygitgui/git/repo.py` | Everything that runs `git`: parsing, operations, streaming output, cancellation. No Qt here, so it is tested on its own. |
| `caygitgui/git/graph.py` | Lays out the commit graph in lanes. |
| `caygitgui/git/errors.py` | Plain-language explanations of common git errors. |
| `caygitgui/ui/` | The PyQt6 interface: main window, repository tab, sidebar, history, file status, progress window. |
| `caygitgui/askpass.py` | The small dialog git and ssh call to ask for credentials. |
| `caygitgui/update.py` | Looks for, verifies and installs updates from the build server. |
| `caygitgui/translations.py` | All translations. |
| `tests/` | Backend tests (`test_git.py`), UI tests (`test_ui.py`), translation checks (`test_i18n.py`). |
| `tools/screenshots.py` | Regenerates the README screenshots from a made-up demo repository. |

A few rules the code follows:

- **git does the work.** cayGitGui runs the system `git` command and parses its machine-readable output; it never edits `.git` by itself.
- **Nothing blocks the window.** Operations go through `RepoWidget.run_op`, which runs them on a worker thread with the progress window.
- **Ask before destroying.** Anything that deletes, discards or rewrites asks first, with *Cancel* as the default button.

## Translations

UI text is written in English inside `_("…")`. Every string must have a row in `caygitgui/translations.py`
with Italian, French, Spanish and German, keeping the `{placeholders}` identical; `tests/test_i18n.py` fails if one is missing.

French, Spanish and German were written by a non-native speaker: corrections from native speakers are especially welcome.
To add a language, add it to `LANGUAGES` and `_COLUMNS` in `caygitgui/i18n.py` and a column to every row of the table.

## Pull requests

- Keep each pull request about one thing, and describe what changes for the user.
- Add or update tests for what you change; UI behaviour can be tested off-screen like the existing tests in `tests/test_ui.py`.
- If the interface changes visibly, run `python3 tools/screenshots.py` and commit the new pictures.
- If the app changes, increase the version in both `caygitgui/__init__.py` and `pyproject.toml`:
  installed copies are offered an update only when the version is higher.
- Describe the change in `CHANGELOG.md`, under the new version (or *Unreleased* if the app itself does not change).
- New source files start with the two license lines used by the existing ones:
  `# SPDX-License-Identifier: GPL-3.0-or-later` and the copyright line.

By contributing you agree that your work is released under the project's license, the
[GNU GPL v3 or later](LICENSE).
