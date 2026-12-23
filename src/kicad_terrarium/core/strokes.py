"""Thin lines drawn with ordinary characters, as with a pen.

A cell of the canvas is two dots wide and four dots high, which is close to square dots in
a terminal. Each cell belongs to one line, so that two lines never melt into an odd letter.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

ACROSS = 2
DOWN = 4


@dataclass(frozen=True)
class Cell:
    """One character, how bright it is from 0 to 1, and which line it belongs to."""

    char: str
    tone: float
    rank: int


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


class Canvas:
    """A page of characters. A line or a text with a higher rank covers a lower one."""

    def __init__(self, columns: int, rows: int) -> None:
        self.columns = columns
        self.rows = rows
        self.cells: dict[tuple[int, int], Cell] = {}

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

    def line(self, points: Iterable[tuple[float, float, float]], rank: int = 0) -> None:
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

    def text(self, column: int, row: int, words: str, tone: float, rank: int) -> None:
        for offset, char in enumerate(words):
            self._set(column + offset, row, Cell(char, tone, rank))
