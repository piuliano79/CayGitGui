# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Split a unified diff into hunks so single hunks can be staged or discarded."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Hunk:
    start: int  # index of the "@@" line within the diff's lines
    end: int    # index one past the hunk's last line


def split_lines(diff: str) -> list[str]:
    return diff.split("\n")


def parse_hunks(diff: str) -> tuple[list[str], list[Hunk]]:
    """Return (file header lines, hunks). Only single-file diffs are supported."""
    lines = split_lines(diff)
    header: list[str] = []
    hunks: list[Hunk] = []
    for i, line in enumerate(lines):
        if line.startswith("@@"):
            if hunks:
                hunks[-1].end = i
            hunks.append(Hunk(i, len(lines)))
        elif not hunks:
            header.append(line)
    # Trailing empty string from the final newline does not belong to a hunk.
    if hunks and lines and lines[-1] == "":
        hunks[-1].end = min(hunks[-1].end, len(lines) - 1)
    return header, hunks


def hunk_at_line(diff: str, line_no: int) -> int | None:
    """Index of the hunk containing the given 0-based line, or None."""
    _, hunks = parse_hunks(diff)
    for idx, h in enumerate(hunks):
        if h.start <= line_no < h.end:
            return idx
    return None


def hunk_patch(diff: str, index: int) -> str:
    """A patch containing the file header and only the given hunk."""
    lines = split_lines(diff)
    header, hunks = parse_hunks(diff)
    h = hunks[index]
    body = lines[h.start:h.end]
    return "\n".join(header + body) + "\n"


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$")


@dataclass
class HunkHeader:
    number: int     # 1-based position of the hunk within its file
    first: int      # first line of the range, in the new file (old file for pure deletions)
    last: int       # last line of the range
    context: str    # function/section name git prints after the second "@@"


@dataclass
class DiffLine:
    old: int | None = None          # line number in the old file
    new: int | None = None          # line number in the new file
    hunk: HunkHeader | None = None  # set on "@@" lines


def number_lines(diff: str) -> list[DiffLine]:
    """Line numbers (old/new) for every line of a unified diff, one entry per line.

    Multi-file diffs restart the hunk count at every ``diff --git`` header.
    Combined diffs (``@@@``) get no numbers.
    """
    result: list[DiffLine] = []
    old = new = None
    count = 0
    for line in split_lines(diff):
        if line.startswith("diff "):
            count = 0
            old = new = None
            result.append(DiffLine())
            continue
        m = _HUNK_RE.match(line)
        if m:
            count += 1
            old, new = int(m.group(1)), int(m.group(3))
            old_len = int(m.group(2)) if m.group(2) is not None else 1
            new_len = int(m.group(4)) if m.group(4) is not None else 1
            first, length = (new, new_len) if new_len else (old, old_len)
            first = max(first, 1)
            result.append(DiffLine(hunk=HunkHeader(count, first, first + max(length, 1) - 1,
                                                   m.group(5).strip())))
            continue
        if old is None or line.startswith("\\") or line.startswith("@@"):
            result.append(DiffLine())
        elif line.startswith("+"):
            result.append(DiffLine(new=new))
            new += 1
        elif line.startswith("-"):
            result.append(DiffLine(old=old))
            old += 1
        elif line.startswith(" "):
            result.append(DiffLine(old=old, new=new))
            old += 1
            new += 1
        else:  # empty trailing line or anything unexpected
            result.append(DiffLine())
    return result
