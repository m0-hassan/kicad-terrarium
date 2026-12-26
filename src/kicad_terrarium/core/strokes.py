"""A page of characters, and the lines and texts on it.

``Canvas.line`` follows living shapes such as leaves with ordinary characters, as with a pen. For
that, a cell is two dots wide and four dots high, which makes the dots nearly square. Each cell
belongs to one line, so that two lines never melt into an odd letter. The lines of a symbol are
``strokes``, which ``core.pen`` and ``core.picture`` draw.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

Point = tuple[float, float]

ACROSS = 2
DOWN = 4
_LOOSE = 0.1


class Fill(Enum):
    """What is inside a line: nothing, a very light tint, or its own color."""

    NOTHING = 0
    TINT = 1
    SOLID = 2


@dataclass(frozen=True)
class Stroke:
    """A line through points in columns and rows.

    Most lines are straight from one point to the next. The points of a ``smooth`` one follow a
    curve. An area also counts as closed if its line ends somewhere else.
    """

    points: tuple[Point, ...]
    tone: float
    smooth: bool = False
    fill: Fill = Fill.NOTHING


@dataclass(frozen=True)
class Round:
    """A circle, or one that is wider or higher because of the shape of the characters."""

    middle: Point
    wide: float
    high: float


@dataclass(frozen=True)
class Cell:
    """One character, how bright it is from 0 to 1, and which line it belongs to."""

    char: str
    tone: float
    rank: float


def limits(points: Iterable[Point]) -> tuple[float, float, float, float]:
    """The smallest and the largest x of some points, and then the same for y."""
    across, up = zip(*points, strict=True)
    return min(across), max(across), min(up), max(up)


def round_shape(points: Sequence[Point]) -> Round | None:
    """What a curve goes around if that is a whole circle."""
    left, right, top, bottom = limits(points)
    wide, high = (right - left) / 2, (bottom - top) / 2
    if not wide or not high or math.dist(points[0], points[-1]) > _LOOSE * wide:
        return None
    x, y = (left + right) / 2, (top + bottom) / 2
    far = [math.hypot((a - x) / wide, (b - y) / high) for a, b in points]
    return Round((x, y), wide, high) if min(far) > 1 - _LOOSE and max(far) < 1 + _LOOSE else None


def rounded(points: list[Point], tall: float) -> list[Point]:
    """A circle that looks like one if a character is ``tall`` times as high as twice its width.

    It only grows, so that the lines that end at it still reach it. Other curves stay as they are.
    """
    shape = round_shape(points)
    if shape is None or tall <= 0:
        return points
    (x, y), across, down = shape.middle, max(1.0, tall), max(1.0, 1 / tall)
    return [(x + (a - x) * across, y + (b - y) * down) for a, b in points]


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


PLAIN_DOTS = tuple(_character(dots) for dots in range(1 << ACROSS * DOWN))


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
                self._set(column, row, Cell(PLAIN_DOTS[dots], tone, rank))

    def text(self, column: int, row: int, words: str, tone: float, rank: float) -> None:
        for offset, char in enumerate(words):
            self._set(column + offset, row, Cell(char, tone, rank))
