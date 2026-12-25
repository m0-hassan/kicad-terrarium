"""A page of styled characters as plain data, for whatever puts it on a terminal."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from kicad_terrarium.core.strokes import Canvas

SHADES = 8
PLAIN, STRONG, QUIET, MARK, PIN, LEAF = range(6)


def leaf(tone: float) -> int:
    """The style for a green from dark (0) to bright (1)."""
    return LEAF + min(SHADES - 1, max(0, int(tone * SHADES)))


def _glyphs(text: str) -> list[tuple[str, int]]:
    """The characters of a text and how many columns each takes, accents with their letter."""
    glyphs: list[tuple[str, int]] = []
    for char in text:
        if unicodedata.combining(char) and glyphs:
            glyphs[-1] = glyphs[-1][0] + char, glyphs[-1][1]
        elif char.isprintable():
            glyphs.append((char, 2 if unicodedata.east_asian_width(char) in "WF" else 1))
        else:
            glyphs.append(("?", 1))
    return glyphs


@dataclass(frozen=True)
class Backdrop:
    """A drawing whose lines lie behind the text as a picture, and the place of its first cell."""

    canvas: Canvas
    column: int
    row: int


class Page:
    """One screenful. What is put later covers what was there.

    A character that is two columns wide leaves an empty text in its second one.
    """

    def __init__(self, columns: int, rows: int) -> None:
        self.columns = columns
        self.rows = rows
        self.cells: dict[tuple[int, int], tuple[str, int]] = {}
        self.backdrop: Backdrop | None = None

    def put(
        self, column: int, row: int, text: str, style: int = PLAIN, end: int | None = None
    ) -> int:
        """Write a text, cut off with dots before ``end``. Returns the column after it."""
        room = (self.columns if end is None else min(end, self.columns)) - column
        glyphs = _glyphs(text)
        if sum(width for _char, width in glyphs) > room:
            while glyphs and (glyphs[-1][0] == " " or sum(w for _c, w in glyphs) > room - 2):
                glyphs.pop()
            glyphs += [(".", 1)] * min(2, max(0, room))
        for char, width in glyphs:
            if 0 <= row < self.rows:
                self.cells[column, row] = char, style
                if width == 2:
                    self.cells[column + 1, row] = "", style
            column += width
        return column

    def lay(self, canvas: Canvas, left: int, top: int, style: Callable[[float], int]) -> None:
        for (column, row), cell in canvas.cells.items():
            self.put(left + column, top + row, cell.char, style(cell.tone))

    def runs(self, row: int) -> Iterator[tuple[int, str, int]]:
        """The row as pieces of one style each, without its blank parts."""
        start, text, style = 0, "", PLAIN
        for column in range(self.columns):
            char, found = self.cells.get((column, row), (None, PLAIN))
            if text and (char is None or found != style):
                yield start, text, style
                text = ""
            if char:
                if not text:
                    start, style = column, found
                text += char
        if text:
            yield start, text, style

    def text(self) -> str:
        """The page without its styles."""
        lines = (
            "".join(
                self.cells.get((column, row), (" ", PLAIN))[0] for column in range(self.columns)
            )
            for row in range(self.rows)
        )
        return "\n".join(line.rstrip() for line in lines)
