# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Lay out the commit graph into lanes, one row per commit.

Each row gets the column of its node and a list of edges. An edge joins two
points of the row's cell: ``(column, y)`` where ``y`` is 0.0 (top of the row),
0.5 (the node's height) or 1.0 (bottom). Drawing every row's edges one under
another produces the continuous branch lines.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .repo import Commit


@dataclass
class Edge:
    x1: int
    y1: float
    x2: int
    y2: float
    color: int  # lane index used to pick the color


@dataclass
class GraphRow:
    column: int
    color: int
    edges: list[Edge] = field(default_factory=list)
    width: int = 1  # number of lanes used in this row
    is_merge: bool = False


def layout(commits: list[Commit]) -> list[GraphRow]:
    lanes: list[str | None] = []      # sha expected next in each lane
    lane_color: list[int] = []        # color id for each lane
    next_color = 0
    rows: list[GraphRow] = []

    def free_slot() -> int:
        for i, v in enumerate(lanes):
            if v is None:
                return i
        lanes.append(None)
        lane_color.append(0)
        return len(lanes) - 1

    for c in commits:
        # Where does this commit go?
        matches = [i for i, v in enumerate(lanes) if v == c.sha]
        if matches:
            col = matches[0]
        else:
            col = free_slot()
            lane_color[col] = next_color
            next_color += 1
        color = lane_color[col]
        row = GraphRow(column=col, color=color, is_merge=len(c.parents) > 1)

        # Top half: lines coming in from above.
        for i, v in enumerate(lanes):
            if v is None:
                continue
            if v == c.sha:
                row.edges.append(Edge(i, 0.0, col, 0.5, lane_color[i]))
            else:
                row.edges.append(Edge(i, 0.0, i, 1.0, lane_color[i]))

        # Lanes that converged into this commit are free now.
        for i in matches:
            lanes[i] = None

        # Bottom half: lines leaving towards the parents.
        if c.parents:
            first = c.parents[0]
            existing = [i for i, v in enumerate(lanes) if v == first]
            if existing and existing[0] != col:
                # First parent already has a lane: join it, free ours.
                target = existing[0]
                row.edges.append(Edge(col, 0.5, target, 1.0, lane_color[target]))
            else:
                lanes[col] = first
                lane_color[col] = color
                row.edges.append(Edge(col, 0.5, col, 1.0, color))
            for p in c.parents[1:]:
                existing = [i for i, v in enumerate(lanes) if v == p]
                if existing:
                    target = existing[0]
                else:
                    target = free_slot()
                    lanes[target] = p
                    lane_color[target] = next_color
                    next_color += 1
                row.edges.append(Edge(col, 0.5, target, 1.0, lane_color[target]))

        # Trim unused lanes at the right.
        while lanes and lanes[-1] is None:
            lanes.pop()
            lane_color.pop()

        used = [col] + [max(e.x1, e.x2) for e in row.edges]
        row.width = max(used) + 1
        rows.append(row)
    return rows
