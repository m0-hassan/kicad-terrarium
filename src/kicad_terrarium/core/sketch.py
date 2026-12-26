"""A symbol as a small drawing in characters, for looking at a part before taking it.

Every drawing follows the same rules, so that all parts look like one family:

- A pin beside the body is 4 characters long and one above or below it 2 rows. Its number is
  outside with a blank before it, and its name is inside with a blank after the outline.
- A box with pins around it is laid out anew: one row for each pin, one blank row between
  groups, and a body that is as wide as the names need. Parts with few pins get a blank row
  between all pins, so that small and medium parts end up about the same size.
- Every other symbol keeps its shape. It is enlarged by a whole number until it is as large as
  a small box, so that its pins still meet the rows.
- ``core.pen`` draws the lines: box characters where they are straight, dots where they lean or
  bend. What is hardly larger than a character, such as an arrowhead, becomes one.
- Texts never touch each other or a line. What doesn't fit is left out, not squeezed.
"""

from __future__ import annotations

from kicad_terrarium.core.sketch_chip import chip_body, draw_chip
from kicad_terrarium.core.sketch_shape import draw_shape
from kicad_terrarium.core.sketch_symbol import Sketch as Sketch
from kicad_terrarium.core.sketch_symbol import read_sketch as read_sketch
from kicad_terrarium.core.strokes import Canvas


def draw_sketch(sketch: Sketch, columns: int, rows: int, tall: float = 1) -> Canvas | None:
    """The drawing, or None if the part is too wide. One with too many rows ends with dots.

    ``tall`` says how much higher a character is than twice its width, so that circles are round.
    Every character has its tone from ``core.sketch_pieces``: ``LINE``, ``PIN``, ``NUMBER`` or
    ``NAME``.
    """
    body = chip_body(sketch)
    if body is not None:
        return draw_chip(sketch, body, columns, rows)
    return draw_shape(sketch, columns, rows, tall)
