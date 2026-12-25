"""What the drawings of all symbols share: grid, tones, outlines, and the pins beside a part."""

from __future__ import annotations

import math
from collections.abc import Iterable

from kicad_terrarium.core.sketch_symbol import Side, Sketch, SketchPin
from kicad_terrarium.core.strokes import Canvas, Point, Stroke

COLUMN = 1.27
ROW = 2.54
LEAD = 4
DROP = 2
LINE, PIN, NUMBER, NAME = range(4)
BEHIND, MARK = -1, 0.5
_POINTS_OF_A_RING = 48
_OUTWARD: dict[Side, Point] = {
    "left": (-1, 0),
    "right": (1, 0),
    "above": (0, -0.5),
    "below": (0, 0.5),
}


def limits(points: Iterable[Point]) -> tuple[float, float, float, float]:
    """The smallest and the largest x of some points, and then the same for y."""
    across, up = zip(*points, strict=True)
    return min(across), max(across), min(up), max(up)


def space_beside(sketch: Sketch, side: Side) -> int:
    """How many columns the pins of one side take with their numbers."""
    pins = sketch.pins_at(side)
    if not pins:
        return 0
    return LEAD + (max(len(pin.number) for pin in pins) + 1 if sketch.numbers else 0)


def draw_outline(canvas: Canvas, left: int, top: int, width: int, height: int) -> None:
    edge = "-" * (width - 2)
    canvas.text(left, top, f".{edge}.", LINE, LINE)
    canvas.text(left, top + height - 1, f"'{edge}'", LINE, LINE)
    for row in range(top + 1, top + height - 1):
        canvas.text(left, row, "|", LINE, LINE)
        canvas.text(left + width - 1, row, "|", LINE, LINE)


def draw_pin_beside(
    canvas: Canvas, sketch: Sketch, pin: SketchPin, row: int, inner: int, outer: int
) -> None:
    """A pin from the column next to the body to its free end, and its number behind that."""
    first, last = sorted((inner, outer))
    canvas.text(first, row, "-" * (last - first + 1), PIN, BEHIND)
    if pin.inverted:
        canvas.text(inner, row, "o", PIN, PIN)
    if sketch.numbers:
        start = outer - 1 - len(pin.number) if outer <= inner else outer + 2
        canvas.text(start, row, pin.number, NUMBER, NUMBER)


def stroke_pin(canvas: Canvas, pin: SketchPin, inner: Point, outer: Point) -> None:
    """A pin from the body to its free end. An inverted one begins with a ring, a column wide."""
    if pin.inverted:
        across, down = _OUTWARD[pin.side]
        x, y = inner[0] + across / 2, inner[1] + down / 2
        angles = [math.tau * step / _POINTS_OF_A_RING for step in range(_POINTS_OF_A_RING + 1)]
        ring = tuple((x + math.cos(angle) / 2, y + math.sin(angle) / 4) for angle in angles)
        canvas.strokes.append(Stroke(ring, PIN, smooth=True))
        inner = inner[0] + across, inner[1] + down
    canvas.strokes.append(Stroke((inner, outer), PIN))


def words_of(canvas: Canvas) -> Canvas:
    """The numbers and names in a drawing, without its lines."""
    words = Canvas(canvas.columns, canvas.rows)
    words.cells = {at: cell for at, cell in canvas.cells.items() if cell.tone in {NUMBER, NAME}}
    return words


def cut_off(canvas: Canvas, rows: int, middle: int, more: int) -> None:
    """End a drawing that is too tall, and say how many pins are missing."""
    canvas.rows, canvas.reach = rows, rows - 1
    canvas.cells = {place: cell for place, cell in canvas.cells.items() if place[1] < canvas.reach}
    canvas.strokes = [
        stroke for stroke in canvas.strokes if min(y for _x, y in stroke.points) < canvas.reach
    ]
    words = f"... {more} more"
    start = max(0, middle - len(words) // 2)
    canvas.columns = max(canvas.columns, start + len(words))
    canvas.text(start, rows - 1, words, NUMBER, NUMBER)
