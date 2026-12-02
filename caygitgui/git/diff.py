# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Split a unified diff into hunks so single hunks can be staged or discarded."""
from __future__ import annotations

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
