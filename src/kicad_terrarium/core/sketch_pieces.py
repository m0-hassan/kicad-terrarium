"""What the drawings of all symbols share: the grid, the tones and the pins."""

from __future__ import annotations

import math

from kicad_terrarium.core.pen import draw_lines
from kicad_terrarium.core.sketch_symbol import Side, Sketch, SketchPin
from kicad_terrarium.core.strokes import Canvas, Point, Stroke

COLUMN = 1.27
ROW = 2.54
LEAD = 4
DROP = 2
LINE, PIN, NUMBER, NAME = range(4)
_POINTS_OF_A_RING = 48
_OUTSIDE = 2
_OUTWARD: dict[Side, Point] = {
    "left": (-1, 0),
    "right": (1, 0),
    "above": (0, -0.5),
    "below": (0, 0.5),
}


def space_beside(sketch: Sketch, side: Side) -> int:
    """How many columns the pins of one side take with their numbers."""
    pins = sketch.pins_at(side)
    if not pins:
        return 0
    return LEAD + (max(len(pin.number) for pin in pins) + 1 if sketch.numbers else 0)


def _near(canvas: Canvas, point: Point) -> Point:
    """The point, or the nearest one that is hardly outside. It keeps a level line level."""
    x, y = point
    return min(max(x, -_OUTSIDE), canvas.columns + _OUTSIDE), min(
        max(y, -_OUTSIDE), canvas.rows + _OUTSIDE
    )


def draw_pin(canvas: Canvas, pin: SketchPin, inner: Point, outer: Point) -> None:
    """A pin from the body to its free end. An inverted one begins with a ring, a column wide.

    A pin can be far away from the body. What is outside the canvas isn't drawn.
    """
    inner, outer = _near(canvas, inner), _near(canvas, outer)
    if pin.inverted:
        across, down = _OUTWARD[pin.side]
        x, y = inner[0] + across / 2, inner[1] + down / 2
        angles = [math.tau * step / _POINTS_OF_A_RING for step in range(_POINTS_OF_A_RING + 1)]
        ring = tuple((x + math.cos(angle) / 2, y + math.sin(angle) / 4) for angle in angles)
        canvas.strokes.append(Stroke(ring, PIN, smooth=True))
        inner = inner[0] + across, inner[1] + down
    canvas.strokes.append(Stroke((inner, outer), PIN))


def draw_pin_beside(canvas: Canvas, sketch: Sketch, pin: SketchPin, inner: Point, end: int) -> None:
    """A pin from the body to this column, and its number behind that."""
    draw_pin(canvas, pin, inner, (end, inner[1]))
    if sketch.numbers:
        start = end - 1 - len(pin.number) if pin.side == "left" else end + 1
        canvas.text(start, math.floor(inner[1] + 1e-6), pin.number, NUMBER, NUMBER)


def draw_characters(canvas: Canvas) -> None:
    """Draw the lines with characters too, wherever there is no text."""
    for place, cell in draw_lines(canvas.strokes).items():
        if 0 <= place[0] < canvas.columns and 0 <= place[1] < canvas.rows:
            canvas.cells.setdefault(place, cell)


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
