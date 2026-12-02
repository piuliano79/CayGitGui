# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
"""Small vector icons drawn with QPainter, so they look the same on every theme,
plus the cayGitGui application icon."""
from __future__ import annotations

from functools import lru_cache

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen,
                         QPixmap)

GRAY = "#5f6b7a"
BLUE = "#2b7de0"
GREEN = "#2ca25f"
AMBER = "#d9a400"
PURPLE = "#8a5cd1"
TEAL = "#1596a8"

_SIZE = 32  # drawn at 32 px, Qt scales it down crisply


def _pen(color: str, width: float = 2.6) -> QPen:
    p = QPen(QColor(color), width)
    p.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return p


@lru_cache(maxsize=None)
def icon(name: str, color: str = GRAY) -> QIcon:
    pm = QPixmap(_SIZE, _SIZE)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(_pen(color))
    p.setBrush(Qt.BrushStyle.NoBrush)
    c = QColor(color)
    if name == "status":            # document with lines
        p.drawRoundedRect(QRectF(7, 3, 18, 26), 3, 3)
        for y in (11, 16, 21):
            p.drawLine(QPointF(11, y), QPointF(21, y))
    elif name == "history":         # clock
        p.drawEllipse(QRectF(4, 4, 24, 24))
        p.drawLine(QPointF(16, 16), QPointF(16, 9))
        p.drawLine(QPointF(16, 16), QPointF(21, 19))
    elif name in ("branch", "branch_head"):
        p.drawLine(QPointF(10, 8), QPointF(10, 24))
        path = QPainterPath(QPointF(22, 10))
        path.cubicTo(QPointF(22, 18), QPointF(10, 15), QPointF(10, 22))
        p.drawPath(path)
        p.setBrush(c if name == "branch_head" else QColor("white"))
        for x, y in ((10, 7), (10, 25), (22, 8)):
            p.drawEllipse(QPointF(x, y), 3.6, 3.6)
    elif name == "tag":
        path = QPainterPath(QPointF(4, 6))
        for x, y in ((16, 6), (28, 18), (18, 28), (4, 14)):
            path.lineTo(x, y)
        path.closeSubpath()
        p.drawPath(path)
        p.setBrush(c)
        p.drawEllipse(QPointF(10, 12), 2.2, 2.2)
    elif name == "remote":          # cloud
        path = QPainterPath(QPointF(9, 24))
        path.cubicTo(QPointF(2, 24), QPointF(2, 15), QPointF(9, 15))
        path.cubicTo(QPointF(9, 7), QPointF(21, 6), QPointF(22, 13))
        path.cubicTo(QPointF(30, 12), QPointF(31, 24), QPointF(23, 24))
        path.closeSubpath()
        p.drawPath(path)
    elif name == "stash":           # archive box
        p.drawRoundedRect(QRectF(4, 7, 24, 7), 2, 2)
        p.drawRoundedRect(QRectF(6, 14, 20, 13), 2, 2)
        p.drawLine(QPointF(13, 19), QPointF(19, 19))
    elif name == "folder":
        path = QPainterPath(QPointF(4, 9))
        for x, y in ((12, 9), (15, 12), (28, 12), (28, 26), (4, 26)):
            path.lineTo(x, y)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "workspace":       # monitor
        p.drawRoundedRect(QRectF(4, 5, 24, 17), 2, 2)
        p.drawLine(QPointF(16, 22), QPointF(16, 27))
        p.drawLine(QPointF(10, 27), QPointF(22, 27))
    elif name == "submodule":       # repository inside a folder
        p.drawRoundedRect(QRectF(4, 4, 24, 24), 3, 3)
        p.drawRoundedRect(QRectF(11, 11, 10, 10), 2, 2)
        p.setBrush(c)
        p.drawEllipse(QPointF(16, 16), 1.8, 1.8)
    elif name == "lfs":             # stacked disks: large files
        for y in (6, 13, 20):
            p.drawEllipse(QRectF(5, y, 22, 7))
    elif name == "fetch":           # cloud with an arrow coming down from it
        path = QPainterPath(QPointF(9, 18))
        path.cubicTo(QPointF(2, 18), QPointF(2, 9), QPointF(9, 9))
        path.cubicTo(QPointF(9, 2), QPointF(21, 1), QPointF(22, 8))
        path.cubicTo(QPointF(30, 7), QPointF(31, 18), QPointF(23, 18))
        p.drawPath(path)
        p.drawLine(QPointF(16, 12), QPointF(16, 28))
        p.drawLine(QPointF(11, 23), QPointF(16, 28))
        p.drawLine(QPointF(21, 23), QPointF(16, 28))
    elif name == "plus":
        p.drawLine(QPointF(16, 7), QPointF(16, 25))
        p.drawLine(QPointF(7, 16), QPointF(25, 16))
    elif name == "float":           # two windows: detach / attach
        p.drawRoundedRect(QRectF(11, 5, 16, 14), 2, 2)
        p.setBrush(QColor("white"))
        p.drawRoundedRect(QRectF(5, 13, 16, 14), 2, 2)
    elif name == "close":           # x
        p.drawLine(QPointF(8, 8), QPointF(24, 24))
        p.drawLine(QPointF(24, 8), QPointF(8, 24))
    elif name == "repo":
        p.drawRoundedRect(QRectF(6, 4, 20, 24), 3, 3)
        p.drawLine(QPointF(11, 4), QPointF(11, 28))
        p.setBrush(c)
        p.drawEllipse(QPointF(19, 12), 2.5, 2.5)
    p.end()
    return QIcon(pm)


def app_pixmap(size: int = 256) -> QPixmap:
    """cayGitGui icon: a deep-teal rounded square with a white "c" whose
    opening holds a branch merging back, and an amber HEAD node."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 256

    grad = QLinearGradient(0, 0, 0, size)
    grad.setColorAt(0, QColor("#17a2a0"))
    grad.setColorAt(1, QColor("#0d5e74"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(QRectF(10 * s, 10 * s, 236 * s, 236 * s), 56 * s, 56 * s)

    # the "c": an arc open to the right (Qt angles are 1/16 degree)
    pen = QPen(QColor("white"), 26 * s)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(58 * s, 58 * s, 140 * s, 140 * s), 40 * 16, 280 * 16)

    # a branch leaving the top end of the c and merging into the bottom end
    bpen = QPen(QColor("#ffd166"), 14 * s)
    bpen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(bpen)
    path = QPainterPath(QPointF(182 * s, 83 * s))
    path.cubicTo(QPointF(214 * s, 110 * s), QPointF(214 * s, 146 * s), QPointF(182 * s, 173 * s))
    p.drawPath(path)

    p.setPen(QPen(QColor("#0d5e74"), 8 * s))
    p.setBrush(QColor("white"))
    p.drawEllipse(QPointF(182 * s, 173 * s), 19 * s, 19 * s)
    p.setBrush(QColor("#ffd166"))
    p.drawEllipse(QPointF(182 * s, 83 * s), 21 * s, 21 * s)
    p.end()
    return pm


def app_icon() -> QIcon:
    ic = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(app_pixmap(sz))
    return ic
