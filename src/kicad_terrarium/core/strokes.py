"""Thin lines drawn with ordinary characters, as with a pen.

There are two kinds. ``Canvas.trace`` draws outlines by fixed rules: a flat piece gets one
character in every column, by the height at which it crosses it, and a steep piece gets one
in every row, by the way it leans. ``Canvas.line`` follows living shapes such as leaves more
closely. For that, a cell is two dots wide and four dots high, which makes the dots nearly
square. Each cell belongs to one line, so that two lines never melt into an odd letter.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

Point = tuple[float, float]

ACROSS = 2
DOWN = 4
_FLAT = 1.3
_UPRIGHT = 0.35
_LEVEL = 0.12


class Fill(Enum):
    """What is inside a line: nothing, a very light tint, or its own color."""

    NOTHING = 0
    TINT = 1
    SOLID = 2


@dataclass(frozen=True)
class Stroke:
    """A line through points in columns and rows, for a terminal that can show pictures.

    Most lines are straight from one point to the next. The points of a ``smooth`` one follow a
    curve. An area also counts as closed if its line ends somewhere else.
    """

    points: tuple[Point, ...]
    tone: float
    smooth: bool = False
    fill: Fill = Fill.NOTHING


@dataclass(frozen=True)
class Cell:
    """One character, how bright it is from 0 to 1, and which line it belongs to."""

    char: str
    tone: float
    rank: float


def _character(dots: int) -> str:
    """The character for a piece of one line that covers these dots."""
    left = [row for row in range(DOWN) if dots >> (2 * row) & 1]
    right = [row for row in range(DOWN) if dots >> (2 * row + 1) & 1]
    rows = left + right
    if not rows:
        return " "
    height, middle = max(rows) - min(rows) + 1, sum(rows) / len(rows)
    if not (left and right):
        if height > 2:
            return "|"
        if middle < 1:
            return "'" if right else "`"
        if middle > 2:
            return "," if right else "."
        return "-" if height == 1 else ":"
    rise = sum(left) / len(left) - sum(right) / len(right)
    if height > 2:
        return "|" if abs(rise) < 1 else "/" if rise > 0 else "\\"
    if middle < 0.8:
        return "'" if rise >= 0 else "`"
    if middle > 2.6:
        return "_"
    if middle > 2.2:
        return "," if rise > 0 else "."
    return "-"


_CHARACTERS = tuple(_character(dots) for dots in range(1 << ACROSS * DOWN))


def _height_character(depth: float, slope: float) -> str:
    """The character for a flat line that crosses a column at this depth of its row, 0 to 1."""
    if abs(slope) < _LEVEL and 0.2 < depth < 0.9:
        return "-"
    return "'" if depth <= 0.37 else "-" if depth <= 0.62 else "." if depth <= 0.87 else "_"


def _way(start: Point, end: Point) -> tuple[bool, bool]:
    """Whether a piece is flat, and whether it runs to the right, or down if it is steep."""
    across, down = end[0] - start[0], end[1] - start[1]
    flat = abs(across) >= _FLAT * abs(down)
    return flat, (across if flat else down) >= 0


def _pieces(points: Sequence[Point]) -> list[tuple[bool, list[Point]]]:
    """Split a path where it turns from flat to steep or goes back."""
    pieces: list[tuple[bool, list[Point]]] = []
    last = None
    for start, end in zip(points, points[1:], strict=False):
        way = _way(start, end)
        if way != last:
            pieces.append((way[0], [start]))
            last = way
        pieces[-1][1].append(end)
    return pieces


def _at(points: Sequence[Point], place: float) -> tuple[float, float]:
    """The second coordinate and its slope where the first one is ``place``."""
    for (a, b), (c, d) in zip(points, points[1:], strict=False):
        if c > a and place <= c:
            slope = (d - b) / (c - a)
            return b + slope * (max(place, a) - a), slope
    return points[-1][1], 0.0


def _middles(start: float, end: float) -> range:
    """The cells whose middle lies on the way, or the one cell that has all of it."""
    first, last = math.ceil(start - 0.5 - 1e-6), math.floor(end - 0.5 + 1e-6)
    return range(first, last + 1) if last >= first else range(math.floor((start + end) / 2), 0)


class Canvas:
    """A page of characters. A line or a text with a higher rank covers a lower one.

    A drawing also has its lines as ``strokes``, which end where the row ``reach`` begins.
    """

    def __init__(self, columns: int, rows: int) -> None:
        self.columns = columns
        self.rows = rows
        self.reach = rows
        self.cells: dict[tuple[int, int], Cell] = {}
        self.strokes: list[Stroke] = []

    @property
    def width(self) -> int:
        return self.columns * ACROSS

    @property
    def height(self) -> int:
        return self.rows * DOWN

    def _set(self, column: int, row: int, cell: Cell) -> None:
        there = self.cells.get((column, row))
        if 0 <= column < self.columns and 0 <= row < self.rows:
            if there is None or cell.rank >= there.rank:
                self.cells[column, row] = cell

    def trace(self, points: Sequence[Point], tone: float = 0.0, rank: float = 0) -> None:
        """Draw an outline through points in columns and rows. Steep pieces keep the corners."""
        for flat, piece in sorted(_pieces(points), key=lambda item: not item[0]):
            run = piece if flat else [(y, x) for x, y in piece]
            run = run if run[-1][0] >= run[0][0] else run[::-1]
            level = max(b for _a, b in run) - min(b for _a, b in run) < 0.05
            cells = _middles(run[0][0], run[-1][0])
            for place in cells or range(cells.start, cells.start + 1):
                other, slope = _at(run, place + 0.5)
                if not flat:
                    lean = "|" if abs(slope) < _UPRIGHT else "/" if slope < 0 else "\\"
                    self._set(math.floor(other + 1e-6), place, Cell(lean, tone, rank))
                elif level:
                    self._set(place, math.floor(other + 1e-6), Cell("-", tone, rank))
                else:
                    row = math.ceil(other - 1e-6) - 1
                    self._set(place, row, Cell(_height_character(other - row, slope), tone, rank))

    def line(self, points: Iterable[tuple[float, float, float]], rank: float = 0) -> None:
        """Draw through points of x, y and tone that lie at most one dot apart.

        A cell in which the line leaves a single dot on its way is skipped, because
        the stray mark beside a clean stroke looks like dirt.
        """
        touched: dict[tuple[int, int], tuple[int, float]] = {}
        for x, y, tone in points:
            across, down = math.floor(x), math.floor(y)
            place = across // ACROSS, down // DOWN
            dot = 1 << (down % DOWN * 2 + across % ACROSS)
            dots, brightest = touched.get(place, (0, tone))
            touched[place] = dots | dot, max(brightest, tone)
        for number, ((column, row), (dots, tone)) in enumerate(touched.items()):
            if dots & (dots - 1) or number in {0, len(touched) - 1}:
                self._set(column, row, Cell(_CHARACTERS[dots], tone, rank))

    def text(self, column: int, row: int, words: str, tone: float, rank: float) -> None:
        for offset, char in enumerate(words):
            self._set(column + offset, row, Cell(char, tone, rank))
