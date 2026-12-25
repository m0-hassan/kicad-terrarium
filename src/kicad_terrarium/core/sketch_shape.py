"""Draw a symbol that isn't a box with pins in the shape that it has in KiCad.

It is enlarged by a whole number until it is about as large as a small box, so that its pins
still meet the rows. What is smaller than a character, such as an arrowhead, becomes one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from kicad_terrarium.core.sketch_pieces import (
    BEHIND,
    COLUMN,
    DROP,
    LEAD,
    LINE,
    MARK,
    NAME,
    NUMBER,
    PIN,
    ROW,
    cut_off,
    draw_outline,
    draw_pin_beside,
    limits,
    space_beside,
    stroke_pin,
)
from kicad_terrarium.core.sketch_symbol import Box, Side, Sketch, SketchPin
from kicad_terrarium.core.strokes import Canvas, Point, Stroke

WIDEST_SHAPE, TALLEST_SHAPE, LARGEST_SHAPE = 23, 9, 4
_STRAIGHT = 8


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


def _plan_shape(sketch: Sketch, bounds: tuple[float, float, float, float], size: float) -> _Shape:
    """Place a shape that is enlarged this many times. The first pins decide where its grid is."""
    left, right, bottom, top = bounds
    beside = [*sketch.pins_at("left"), *sketch.pins_at("right")]
    upright = [*sketch.pins_at("above"), *sketch.pins_at("below")]
    x0, y0 = upright[0].x if upright else 0.0, beside[0].y if beside else 0.0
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
    sketch: Sketch, bounds: tuple[float, float, float, float], columns: int, rows: int
) -> _Shape | None:
    """The largest whole enlargement that keeps the shape as small as its family.

    A shape that is too tall for the page is cut off. One that is too wide is halved,
    unless two of its pins would meet.
    """
    wide, high = (bounds[1] - bounds[0]) / COLUMN, (bounds[3] - bounds[2]) / ROW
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


def _arrow(across: float, down: float) -> str:
    """The character for a small arrowhead that points this way."""
    if abs(across) > 2.5 * abs(down):
        return ">" if across > 0 else "<"
    return "v" if down > 0 else "^"


def _tip(corners: list[Point]) -> str:
    """The way of a small triangle: its tip is where two sides of the same length meet."""
    x, y = (sum(point[i] for point in corners) / len(corners) for i in (0, 1))

    def difference(tip: Point) -> float:
        sides = [math.hypot(tip[0] - x, 2 * (tip[1] - y)) for x, y in corners if (x, y) != tip]
        return max(sides) - min(sides)

    tip = min(corners, key=lambda corner: round(difference(corner), 3))
    return _arrow(tip[0] - x, tip[1] - y)


def _half_circle(one: list[Point], two: list[Point]) -> list[Point] | None:
    """Both as one curve, if the second goes on where the first ends and comes back below it."""
    for first, second in ((one, two), (two, one), (one[::-1], two), (one, two[::-1])):
        start, middle, end = first[0], first[-1], second[-1]
        if math.dist(middle, second[0]) < 0.1 and abs(start[0] - end[0]) < 0.1:
            return [*first, *second[1:]] if abs(middle[0] - start[0]) > 0.1 else None
    return None


def _join_quarters(curves: list[list[Point]]) -> list[list[Point]]:
    """Coils are often drawn as quarters of a circle. This makes halves of them."""
    joined: list[list[Point]] = []
    for curve in curves:
        for number, other in enumerate(joined):
            half = _half_circle(other, curve) if min(len(curve), len(other)) > _STRAIGHT else None
            if half:
                joined[number] = half
                break
        else:
            joined.append(curve)
    return joined


def _without_barbs(points: list[Point]) -> tuple[list[Point], Point | None]:
    """An arrow is drawn there and back at its tip. Only the shaft is kept, and where the tip is."""
    for number, point in enumerate(points[:-2], 1):
        if number > 1 and points[number + 1 : number + 2] == [point]:
            return points[:number], point
    return points, None


def _draw_plus_signs(canvas: Canvas, curves: list[list[Point]]) -> list[list[Point]]:
    """Two short lines that cross in their middle are a plus sign. Returns the other lines."""
    signs: dict[tuple[float, float], list[int]] = {}
    for number, curve in enumerate(curves):
        left, right, top, bottom = limits(curve)
        if len(curve) == 2 and right - left < 3.8 and bottom - top < 1.9:
            if min(right - left, bottom - top) < 0.05:
                middle = round((left + right) / 2, 1), round((top + bottom) / 2, 1)
                signs.setdefault(middle, []).append(number)
    crossed = {place: pair for place, pair in signs.items() if len(pair) == 2}
    for x, y in crossed:
        canvas.text(math.floor(x), math.floor(y), "+", LINE, MARK)
    used = {number for pair in crossed.values() for number in pair}
    return [curve for number, curve in enumerate(curves) if number not in used]


def _draw_winding(canvas: Canvas, points: list[Point]) -> bool:
    """A small half circle, as in a coil: brackets when it stands, a bow when it lies."""
    left, right, top, bottom = limits(points)
    (first_x, first_y), (x, y), (last_x, last_y) = points[0], points[len(points) // 2], points[-1]
    bulge = x - (first_x + last_x) / 2
    if right - left < 3 and bottom - top < 3 and abs(bulge) > 0.9:
        start = math.ceil(top - 0.6)
        for row in range(start, max(start, math.floor(bottom - 0.4)) + 1):
            side = ")" if bulge > 0 else "("
            canvas.text(math.floor((left + right) / 2), row, side, LINE, LINE)
        return True
    if abs(first_y - last_y) < 0.1 and bottom - top < 1.5 < right - left < 5:
        end = "." if y < first_y else "'"
        bow = end + "-" * (max(2, round(right - left)) - 2) + end
        canvas.text(math.floor(left + 0.5), math.floor(y), bow, LINE, LINE)
        return True
    return False


def _draw_curve(canvas: Canvas, points: list[Point]) -> None:
    """An outline in columns and rows, with one character for what is smaller than that."""
    left, right, top, bottom = limits(points)
    if points[0] == points[-1] and right - left < 3.8 and bottom - top < 1.9:
        if right - left > 0.9:
            mark = "o" if len(points) > _STRAIGHT else _tip(points[:-1])
            middle = math.floor((left + right) / 2), math.floor((top + bottom) / 2)
            canvas.text(*middle, mark, LINE, MARK)
        return
    if len(points) > _STRAIGHT and _draw_winding(canvas, points):
        return
    points, tip = _without_barbs(points)
    canvas.trace(points, LINE, LINE)
    if tip is not None:
        mark = _arrow(tip[0] - points[0][0], tip[1] - points[0][1])
        canvas.text(math.floor(tip[0]), math.floor(tip[1]), mark, LINE, MARK)
    elif len(points) <= _STRAIGHT:
        _draw_corners(canvas, points)


def _draw_corners(canvas: Canvas, points: list[Point]) -> None:
    """A sharp corner that points sideways, such as the output of an amplifier."""
    for number in range(0 if points[0] == points[-1] else 1, len(points) - 1):
        x, y = points[number]
        ends = points[number - 1 if number else -2], points[number + 1]
        sides = [end[0] - x for end in ends]
        lean = [abs(end[1] - y) > 0.05 for end in ends]
        if min(map(abs, sides)) > 2.5 and sides[0] * sides[1] > 0 and any(lean):
            column, row = math.floor(x), math.floor(y)
            for step in (1, 2):
                canvas.cells.pop((column + (step if sides[0] > 0 else -step), row), None)
            canvas.text(column, row, "<" if sides[0] > 0 else ">", LINE, MARK)


def _draw_beside(canvas: Canvas, sketch: Sketch, shape: _Shape, pin: SketchPin) -> None:
    """A pin beside the shape. It reaches as far inside as it has to, to meet a line there."""
    column, row = shape.scale.cell(pin.end)
    if pin.side == "left":
        inner, outer = min(column, shape.last[0]), shape.first[0] - LEAD
    else:
        inner, outer = max(column, shape.first[0]), shape.last[0] + LEAD
    draw_pin_beside(canvas, sketch, pin, row, inner, outer)
    edge = shape.scale.at(pin.end)
    stroke_pin(canvas, pin, edge, (outer + (pin.side == "right"), edge[1]))


def _draw_upright(canvas: Canvas, sketch: Sketch, shape: _Shape, pin: SketchPin) -> None:
    """A pin above or below the shape, with its label beside the free end."""
    column, inner = shape.scale.cell(pin.end)
    length = DROP + shape.steps[pin]
    outer = shape.first[1] - length if pin.side == "above" else shape.last[1] + length
    for row in range(min(inner, outer), max(inner, outer) + 1):
        canvas.text(column, row, "|", PIN, BEHIND)
    edge = shape.scale.at(pin.end)
    stroke_pin(canvas, pin, edge, (edge[0], outer + (pin.side == "below")))
    start = column + 1
    for text, tone in _label(sketch, pin):
        canvas.text(start, outer, text, tone, tone)
        start += len(text) + 1


def _draw_box(canvas: Canvas, scale: _Scale, box: Box) -> None:
    """A box, or a line if it is thinner than a row or a column."""
    (ax, ay), (bx, by) = box
    left, top = scale.cell((min(ax, bx), max(ay, by)))
    right, bottom = scale.cell((max(ax, bx), min(ay, by)))
    if abs(ay - by) / ROW * scale.size < 1.2:
        canvas.text(left, (top + bottom) // 2, "-" * (right - left + 1), LINE, LINE)
    elif right - left < 2:
        for row in range(top, bottom + 1):
            canvas.text(left, row, "|", LINE, LINE)
    else:
        draw_outline(canvas, left, top, right - left + 1, bottom - top + 1)


def _draw_name(canvas: Canvas, scale: _Scale, pin: SketchPin) -> None:
    """The name of a pin inside the shape, if it stays clear of everything there."""
    column, row = scale.cell(pin.end)
    start = column + 2 if pin.side == "left" else column - 1 - len(pin.name)
    around = range(start - 1, start + len(pin.name) + 1)
    if start >= 0 and not any((place, row) in canvas.cells for place in around):
        canvas.text(start, row, pin.name, NAME, NAME)


def draw_shape(sketch: Sketch, columns: int, rows: int) -> Canvas | None:
    """The shape with its pins. A part with too many rows ends with dots, and None is too wide."""
    points = [point for item in (*sketch.curves, *sketch.boxes) for point in item]
    points = points or [pin.end for pin in sketch.pins]
    shape = _choose_shape(sketch, limits(points), columns, rows) if points else None
    if shape is None:
        return None
    canvas, scale = Canvas(shape.columns, shape.rows), shape.scale
    for pin in sketch.pins:
        (_draw_beside if pin.is_beside else _draw_upright)(canvas, sketch, shape, pin)
    for box in sketch.boxes:
        _draw_box(canvas, scale, box)
    canvas.strokes += [
        Stroke(tuple(map(scale.at, line.points)), LINE, line.smooth, line.fill)
        for line in sketch.fine
        if len(line.points) > 1
    ]
    curves = [[scale.at(point) for point in curve] for curve in sketch.curves if len(curve) > 1]
    for curve in _draw_plus_signs(canvas, _join_quarters(curves)):
        _draw_curve(canvas, curve)
    beside = [pin for pin in sketch.pins if pin.is_beside]
    for pin in beside if sketch.names else ():
        _draw_name(canvas, scale, pin)
    if canvas.rows > rows:
        lost = sum(scale.cell(pin.end)[1] >= rows - 1 for pin in beside)
        middle = (shape.first[0] + shape.last[0]) // 2
        cut_off(canvas, rows, middle, lost + len(sketch.pins_at("below")))
    return canvas
