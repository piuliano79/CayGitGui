# Changelog

All notable changes to cayGitGui are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.3.0] - 2026-12-24

### Added
- Updates: at start cayGitGui looks for a newer build on the build server of the local network (`info.json`),
  offers it, verifies its sha256 and installs it. If the server does not answer, nothing happens.
- Screenshots in the README, regenerated with `tools/screenshots.py`.
- `CHANGELOG.md` and `CONTRIBUTING.md`.
- Diff view: old and new line numbers beside every line, and each hunk headed by "Hunk N : Lines X-Y" with its position in the file.

### Changed
- The commit button reads "Commit and push" while "Push changes immediately" is checked; its width stays the same.
- CI uses `actions/checkout@v7` and `actions/setup-python@v7` (Node.js 24).

## [0.2.0] - 2026-12-02

First public release.

### Added
- **Repositories**: bookmark list with search, add / clone / create, one tab per repository, tabs restored at start.
  Single click to open, the current one highlighted, drag to reorder, drop a folder to add it,
  *Locate…* for folders that were moved or renamed.
- **History**: commit graph of all branches with branch/tag badges, commit details, files and diff.
  Older commits load while scrolling. Checkout, new branch/tag, cherry-pick, revert, reset, copy SHA.
- **File status**: staged / unstaged lists, colored diff, Space to stage or unstage, hunk staging,
  discard, *Add to .gitignore*, commit with amend and immediate push.
- **Sidebar**: workspace, branches in `feature/…` folders with ahead/behind badges, tags, remotes with
  their branches, submodules, Git LFS and stashes, with counters and a filter.
- **Merge conflicts**: a bar with *Continue* / *Abort* while a merge, rebase, cherry-pick or revert is in progress;
  keep your version or the incoming one from the right-click menu.
- **Progress window** with git's live output and a *Stop* button; every operation runs in the background.
- **Authentication**: HTTPS credentials asked in a dialog (kept in memory for one hour), SSH key passphrases
  in the same dialog, optional use of saved SSH keys for HTTPS remotes.
- **Pull without tracking information**: offers to link the branch to the remote branch with the same name, or to push it.
- **New branch** name pre-filled from the remote branch it starts from.
- **Automatic refresh** when files or branches change outside the app.
- **Plain-language explanations** of common git errors.
- **Languages**: English, Italian, French, Spanish, German.
- About box with license information and a "Buy me a coffee" link.
- `install.sh` for a per-user install with application menu entry and icon; `requirements.txt`.
- Test suite (backend and off-screen UI) and GitHub Actions CI on Python 3.10 and 3.12.

### Security
- The credential helper script lives in a folder that must belong to the user and be private;
  a folder created by someone else is never used.

[Unreleased]: https://github.com/piuliano79/CayGitGui/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/piuliano79/CayGitGui/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/piuliano79/CayGitGui/releases/tag/v0.2.0
