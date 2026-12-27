"""Draw a symbol that isn't a box with pins in the shape that it has in KiCad.

It is enlarged by a whole number until it is about as large as a small box, so that its pins
still meet the rows.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from kicad_terrarium.core.pen import draw_lines
from kicad_terrarium.core.sketch_pieces import (
    COLUMN,
    DROP,
    LEAD,
    LINE,
    NAME,
    NUMBER,
    ROW,
    cut_off,
    draw_characters,
    draw_pin,
    draw_pin_beside,
    space_beside,
)
from kicad_terrarium.core.sketch_symbol import Outline, Side, Sketch, SketchPin
from kicad_terrarium.core.strokes import Canvas, Point, Stroke, limits, rounded

WIDEST_SHAPE, TALLEST_SHAPE, LARGEST_SHAPE = 23, 9, 4
_TOO_TALL = 1000
_BETWEEN = 0.1
_OFF_GRID = 0.1


@dataclass(frozen=True)
class _Scale:
    """Millimetres to columns and rows. A point of the pin grid lands in the middle of a cell."""

    size: float
    x0: float
    y0: float
    left: int = 0
    top: int = 0

    def at(self, point: Point) -> Point:
        x = (point[0] - self.x0) / COLUMN * self.size + 0.5 + self.left
        y = (self.y0 - point[1]) / ROW * self.size + 0.5 + self.top
        return x, y

    def cell(self, point: Point) -> tuple[int, int]:
        x, y = self.at(point)
        return math.floor(x + 1e-6), math.floor(y + 1e-6)


@dataclass(frozen=True)
class _Shape:
    """Where a free shape and its pins go on a canvas of this size.

    ``first`` and ``last`` are the cells in the corners of the shape itself. ``steps`` says
    how many rows a pin above or below is longer than the others.
    """

    scale: _Scale
    first: tuple[int, int]
    last: tuple[int, int]
    steps: dict[SketchPin, int]
    columns: int
    rows: int

    def moved(self, across: int, down: int) -> _Shape:
        """The same on a canvas with this many more columns on the left and rows at the top."""
        scale = replace(self.scale, left=self.scale.left + across, top=self.scale.top + down)
        first, last = ((x + across, y + down) for x, y in (self.first, self.last))
        return _Shape(scale, first, last, self.steps, self.columns + across, self.rows + down)


def _label(sketch: Sketch, pin: SketchPin) -> list[tuple[str, int]]:
    """The number and the name beside the end of a pin above or below, each with its tone."""
    texts = [(pin.number, NUMBER)] if sketch.numbers else []
    texts += [(pin.name, NAME)] if sketch.names else []
    return [(text, tone) for text, tone in texts if text]


def _end_of_label(sketch: Sketch, pin: SketchPin, column: int) -> int:
    """The last column of the label of a pin in this column, or the pin's own if it has none."""
    return column + len(" ".join(text for text, _tone in _label(sketch, pin)))


def _stairs(sketch: Sketch, scale: _Scale, side: Side) -> dict[SketchPin, int]:
    """How many rows each pin of one side is longer, so that no pin crosses a label.

    Every label stands to the right of its pin. Where the next pin is in the way, the
    label steps outward until that one has ended.
    """
    steps: dict[SketchPin, int] = {}
    placed: list[tuple[int, int]] = []
    for pin in reversed(sketch.pins_at(side)):
        column = scale.cell(pin.end)[0]
        end = _end_of_label(sketch, pin, column)
        steps[pin] = max((step + 1 for other, step in placed if column < other <= end), default=0)
        placed.append((column, steps[pin]))
    return steps


def _grid(places: list[float], pitch: float) -> float:
    """One of these places, from which most of the others are a whole number of steps away."""

    def met(place: float) -> int:
        steps = [(other - place) / pitch for other in places]
        return sum(abs(step - round(step)) < _OFF_GRID for step in steps)

    return max(places, key=met, default=0.0)


def _plan_shape(sketch: Sketch, bounds: tuple[float, float, float, float], size: float) -> _Shape:
    """Place a shape that is enlarged this many times. Most of its pins meet a row or a column."""
    left, right, bottom, top = bounds
    beside = [*sketch.pins_at("left"), *sketch.pins_at("right")]
    upright = [*sketch.pins_at("above"), *sketch.pins_at("below")]
    x0 = _grid([pin.x for pin in upright], COLUMN)
    y0 = _grid([pin.y for pin in beside], ROW)
    flat = _Scale(size, x0, y0)
    corner, opposite = flat.cell((left, top)), flat.cell((right, bottom))
    above, below = _stairs(sketch, flat, "above"), _stairs(sketch, flat, "below")
    head, foot = (DROP + max(steps.values()) if steps else 0 for steps in (above, below))
    first = space_beside(sketch, "left"), head
    last = first[0] + opposite[0] - corner[0], first[1] + opposite[1] - corner[1]
    scale = _Scale(size, x0, y0, first[0] - corner[0], first[1] - corner[1])
    ends = (_end_of_label(sketch, pin, scale.cell(pin.end)[0]) for pin in upright)
    columns = max((last[0] + space_beside(sketch, "right"), *ends)) + 1
    return _Shape(scale, first, last, {**above, **below}, columns, last[1] + foot + 1)


def _choose_shape(
    sketch: Sketch, wide: float, bounds: tuple[float, float, float, float], columns: int, rows: int
) -> _Shape | None:
    """The largest whole enlargement that keeps the shape as small as its family.

    A shape that is too tall for the page is cut off, but no part is as tall as ``_TOO_TALL``.
    One that is too wide is halved, unless two of its pins would meet. ``wide`` is its width in
    every terminal, so that it has the same size in all of them.
    """
    high = (bounds[3] - bounds[2]) / ROW
    if high > _TOO_TALL:
        return None
    for size in range(LARGEST_SHAPE, 0, -1):
        if size > 1 and (wide * size >= WIDEST_SHAPE or high * size >= TALLEST_SHAPE):
            continue
        shape = _plan_shape(sketch, bounds, size)
        if shape.columns <= columns and (size == 1 or shape.rows <= rows):
            return shape
    shape = _plan_shape(sketch, bounds, 0.5)
    cells = {(pin.side, shape.scale.cell(pin.end)) for pin in sketch.pins}
    apart = len(cells) == len({(pin.side, pin.end) for pin in sketch.pins})
    return shape if apart and shape.columns <= columns else None


def _with_room(shape: _Shape, lines: list[Outline], columns: int) -> _Shape:
    """Room for a dotted edge that lies between two cells, because the outer one gets the dots."""
    if not lines:
        return shape
    strokes = _strokes(shape, lines)
    left, _right, top, _bottom = limits(point for stroke in strokes for point in stroke.points)
    if min(left % 1, top % 1) > _BETWEEN and max(left % 1, top % 1) < 1 - _BETWEEN:
        return shape
    places = draw_lines(strokes)
    across, down = (max(0, -min((place[axis] for place in places), default=0)) for axis in (0, 1))
    return shape.moved(across if shape.columns + across <= columns else 0, down)


def _strokes(shape: _Shape, lines: list[Outline]) -> list[Stroke]:
    at = shape.scale.at
    return [Stroke(tuple(map(at, line.points)), LINE, line.smooth, line.fill) for line in lines]


def _is_inside(sketch: Sketch, pin: SketchPin) -> bool:
    """Whether another pin lies further out in the same row, as between two parts side by side."""
    outward = -1 if pin.side == "left" else 1
    beside = (other for other in sketch.pins if other.is_beside and other.y == pin.y)
    return any((other.x - pin.x) * outward > 0 for other in beside)


def _draw_beside(canvas: Canvas, sketch: Sketch, shape: _Shape, pin: SketchPin) -> None:
    """A pin beside the shape. It reaches as far inside as it has to, to meet a line there.

    One between two parts is only as long as it is, and its number is close to it.
    """
    inner, is_left = shape.scale.at(pin.end), pin.side == "left"
    if _is_inside(sketch, pin):
        free = shape.scale.at((pin.x, pin.y))
        draw_pin(canvas, pin, inner, free)
        if sketch.numbers:
            start = math.floor(free[0]) - len(pin.number) if is_left else math.ceil(free[0])
            canvas.text(start, math.floor(free[1] + 1e-6), pin.number, NUMBER, NUMBER)
        return
    end = shape.first[0] - LEAD if is_left else shape.last[0] + LEAD + 1
    draw_pin_beside(canvas, sketch, pin, inner, end)


def _draw_upright(canvas: Canvas, sketch: Sketch, shape: _Shape, pin: SketchPin) -> None:
    """A pin above or below the shape, with its label beside the free end."""
    length = DROP + shape.steps[pin]
    outer = shape.first[1] - length if pin.side == "above" else shape.last[1] + length
    edge = shape.scale.at(pin.end)
    draw_pin(canvas, pin, edge, (edge[0], outer + (pin.side == "below")))
    start = shape.scale.cell(pin.end)[0] + 1
    for text, tone in _label(sketch, pin):
        canvas.text(start, outer, text, tone, tone)
        start += len(text) + 1


def _draw_name(canvas: Canvas, scale: _Scale, pin: SketchPin) -> None:
    """The name of a pin inside the shape, if it stays clear of everything there."""
    column, row = scale.cell(pin.end)
    start = column + 2 if pin.side == "left" else column - 1 - len(pin.name)
    around = range(start - 1, start + len(pin.name) + 1)
    if start >= 0 and not any((place, row) in canvas.cells for place in around):
        canvas.text(start, row, pin.name, NAME, NAME)


def draw_shape(sketch: Sketch, columns: int, rows: int, tall: float) -> Canvas | None:
    """The shape with its pins. A part with too many rows ends with dots, and None is too wide."""
    drawn = [line for line in sketch.lines if len(line.points) > 1]
    lines = [
        replace(line, points=rounded(line.points, tall)) if line.smooth else line for line in drawn
    ]
    ends = [] if drawn else [pin.end for pin in sketch.pins]
    before, points = ([p for line in some for p in line.points] or ends for some in (drawn, lines))
    if not points:
        return None
    left, right, _bottom, _top = limits(before)
    shape = _choose_shape(sketch, (right - left) / COLUMN, limits(points), columns, rows)
    if shape is None:
        return None
    shape = _with_room(shape, lines, columns)
    canvas, scale = Canvas(shape.columns, shape.rows), shape.scale
    for pin in sketch.pins:
        (_draw_beside if pin.is_beside else _draw_upright)(canvas, sketch, shape, pin)
    canvas.strokes += _strokes(shape, lines)
    draw_characters(canvas)
    beside = [pin for pin in sketch.pins if pin.is_beside]
    for pin in beside if sketch.names else ():
        _draw_name(canvas, scale, pin)
    if canvas.rows > rows:
        lost = sum(scale.cell(pin.end)[1] >= rows - 1 for pin in beside)
        middle = (shape.first[0] + shape.last[0]) // 2
        cut_off(canvas, rows, middle, lost + len(sketch.pins_at("below")))
    return canvas
