"""A symbol as a small drawing in characters, for looking at a part before taking it.

KiCad draws symbols on a grid that suits a terminal: pins are 2.54 mm apart, which becomes
one row, and a letter of a pin name is about 1.27 mm wide, which becomes one column.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from kicad_terrarium.core.discover import symbol_name
from kicad_terrarium.core.extract import SymbolDefinition
from kicad_terrarium.core.sexpr import Node, parse
from kicad_terrarium.core.strokes import ACROSS, DOWN, Canvas

Point = tuple[float, float]

COLUMN = 1.27
ROW = 2.54
LINE, PIN, NUMBER, NAME = range(4)
_UNIT = re.compile(r".*_(\d+)_(\d+)")
_OVERLINED = re.compile(r"~\{([^}]*)\}")
_LARGEST = 3.0
_DEEPEST = 20
_MANY = 3
_STRAIGHT = 8


@dataclass(frozen=True)
class SketchPin:
    """A pin from its free end (x, y) into the body. The angle counts from the right."""

    x: float
    y: float
    angle: int
    length: float
    name: str
    number: str
    inverted: bool

    @property
    def end(self) -> Point:
        along = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[self.angle]
        return self.x + along[0] * self.length, self.y + along[1] * self.length


@dataclass
class Sketch:
    """What a preview shows of a symbol: its first unit, and what the library says about it."""

    boxes: list[tuple[Point, Point]] = field(default_factory=list)
    curves: list[list[Point]] = field(default_factory=list)
    pins: list[SketchPin] = field(default_factory=list)
    names: bool = True
    numbers: bool = True
    units: int = 1
    pin_count: int = 0
    description: str = ""
    footprint: str = ""


def _number(node: Node, index: int = 0) -> float:
    return float(node.text(index) or 0)


def _point(node: Node, head: str) -> Point:
    found = node.first(head)
    return (_number(found), _number(found, 1)) if found is not None else (0.0, 0.0)


def _arc(start: Point, middle: Point, end: Point) -> list[Point]:
    """Points along the circle through three points."""
    (ax, ay), (bx, by), (cx, cy) = start, middle, end
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return [start, middle, end]
    a, b, c = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    x = (a * (by - cy) + b * (cy - ay) + c * (ay - by)) / d
    y = (a * (cx - bx) + b * (ax - cx) + c * (bx - ax)) / d
    radius = math.hypot(ax - x, ay - y)
    first, through, last = (math.atan2(py - y, px - x) for px, py in (start, middle, end))
    turn = (last - first) % math.tau
    if (through - first) % math.tau > turn:
        turn -= math.tau
    return [
        (x + radius * math.cos(first + turn * i / 24), y + radius * math.sin(first + turn * i / 24))
        for i in range(25)
    ]


def _add_shapes(sketch: Sketch, unit: Node) -> None:
    for item in unit.children:
        if item.head == "rectangle":
            sketch.boxes.append((_point(item, "start"), _point(item, "end")))
        elif item.head in {"polyline", "bezier"}:
            points = item.first("pts")
            if points is not None:
                sketch.curves.append([(_number(xy), _number(xy, 1)) for xy in points.all("xy")])
        elif item.head == "circle":
            x, y = _point(item, "center")
            radius = float(item.value_of("radius") or 0)
            turns = [math.tau * i / 36 for i in range(37)]
            sketch.curves.append(
                [(x + radius * math.cos(t), y + radius * math.sin(t)) for t in turns]
            )
        elif item.head == "arc":
            ends = (_point(item, head) for head in ("start", "mid", "end"))
            sketch.curves.append(_arc(*ends))


def _hidden(node: Node) -> bool:
    """KiCad writes ``(hide yes)``; before version 9 it was the bare word ``hide``."""
    return node.value_of("hide") == "yes" or any(
        word.text == "hide" and not word.quoted for word in node.words
    )


def _pin(node: Node) -> SketchPin:
    place = node.first("at")
    x, y = _point(node, "at")
    angle = round(_number(place, 2)) % 360 if place is not None else 0
    name = _OVERLINED.sub(r"/\1", node.value_of("name") or "")
    return SketchPin(
        x,
        y,
        angle // 90 * 90,
        float(node.value_of("length") or 0),
        "" if name == "~" else name,
        node.value_of("number") or "",
        "inverted" in (node.text(1) or ""),
    )


def _drop_decoration(sketch: Sketch) -> None:
    """Leave out marks inside the body of a part with several pins, such as a plug icon.

    They are too fine for characters, and they would be in the way of the pin names.
    """
    if len(sketch.pins) <= _MANY or not sketch.boxes:
        return
    sizes = {box: abs((box[1][0] - box[0][0]) * (box[1][1] - box[0][1])) for box in sketch.boxes}
    body = max(sketch.boxes, key=lambda box: sizes[box])
    left, right = sorted((body[0][0], body[1][0]))
    bottom, top = sorted((body[0][1], body[1][1]))

    def inside(points: list[Point]) -> bool:
        return all(left <= x <= right and bottom <= y <= top for x, y in points)

    sketch.boxes = [box for box in sketch.boxes if box == body or not inside(list(box))]
    sketch.curves = [curve for curve in sketch.curves if not inside(curve)]


def read_sketch(name: str, definitions: Mapping[str, SymbolDefinition]) -> Sketch:
    """The first unit of a symbol, drawn by its parent if it only changes the fields."""
    sketch, fields = Sketch(), dict[str, str]()
    for _depth in range(_DEEPEST):
        symbol = parse(definitions[name].block, "symbol", everything=True)
        for item in symbol.all("property"):
            fields.setdefault(item.text() or "", item.text(1) or "")
        parent = symbol.value_of("extends")
        if parent is None:
            break
        name = symbol_name(parent)
    for head, shown in (("pin_names", "names"), ("pin_numbers", "numbers")):
        option = symbol.first(head)
        setattr(sketch, shown, option is None or not _hidden(option))
    units = set()
    for part in symbol.all("symbol"):
        found = _UNIT.fullmatch(part.text() or "")
        unit, style = (int(found[1]), int(found[2])) if found else (0, 0)
        if style > 1:
            continue
        units.add(unit)
        sketch.pin_count += len(part.all("pin"))
        if unit <= 1:
            _add_shapes(sketch, part)
            sketch.pins += [_pin(pin) for pin in part.all("pin") if not _hidden(pin)]
    _drop_decoration(sketch)
    sketch.units = max(1, len(units - {0}))
    sketch.description = fields.get("Description") or fields.get("ki_description") or ""
    sketch.footprint = fields.get("Footprint", "")
    return sketch


@dataclass(frozen=True)
class _Scale:
    """Millimetres to dots. A grid line lands in the middle of its row."""

    left: float
    top: float
    across: float
    down: float
    shift: int

    def x(self, value: float) -> float:
        return (value - self.left) / COLUMN * ACROSS * self.across + 0.5 + self.shift * ACROSS

    def y(self, value: float) -> float:
        return (self.top - value) / ROW * DOWN * self.down + 1.5

    def column(self, value: float) -> int:
        return math.floor(self.x(value)) // ACROSS

    def row(self, value: float) -> int:
        return math.floor(self.y(value)) // DOWN


def _margin(sketch: Sketch, angle: int) -> int:
    """Room for the pin numbers on one side."""
    numbers = [pin.number for pin in sketch.pins if pin.angle == angle]
    return max(map(len, numbers), default=-2) + 2 if sketch.numbers else 0


def _fit(sketch: Sketch, columns: int, rows: int) -> tuple[_Scale, int] | None:
    """The largest scale at which the drawing fits, and the rows it takes there."""
    points = [point for curve in sketch.curves for point in curve]
    points += [point for box in sketch.boxes for point in box]
    points += [point for pin in sketch.pins for point in ((pin.x, pin.y), pin.end)]
    if not points:
        return None
    left, right = min(x for x, _y in points), max(x for x, _y in points)
    bottom, top = min(y for _x, y in points), max(y for _x, y in points)
    margin = _margin(sketch, 0)
    room = columns - margin - _margin(sketch, 180) - 1
    wide, high = (right - left) / COLUMN, (top - bottom) / ROW
    most = _LARGEST if len(sketch.pins) <= _MANY else 2.0
    if sketch.boxes and len(sketch.pins) > 2 * _MANY:
        most = 1.0
    size = next(
        (
            step / 4
            for step in range(round(most * 4), 3, -1)
            if wide * step / 4 <= room and high * step / 4 <= rows - 1
        ),
        1.0,
    )
    across = min(size, room / wide) if wide else size
    if across < 0.5:
        return None
    return _Scale(left, top, across, size, margin), math.floor(high * size) + 1


def _path(scale: _Scale, points: list[Point]) -> list[tuple[float, float, float]]:
    """A curve as dots that lie close together."""
    path: list[tuple[float, float, float]] = []
    dots = [(scale.x(x), scale.y(y)) for x, y in points]
    for (ax, ay), (bx, by) in zip(dots, dots[1:], strict=False):
        steps = max(1, math.ceil(max(abs(bx - ax), abs(by - ay)) * 1.5))
        path += (
            (ax + (bx - ax) * i / steps, ay + (by - ay) * i / steps, 0.0) for i in range(steps + 1)
        )
    return path


def _draw_box(canvas: Canvas, scale: _Scale, box: tuple[Point, Point]) -> None:
    (ax, ay), (bx, by) = box
    left, right = sorted((scale.column(ax), scale.column(bx)))
    top, bottom = sorted((scale.row(ay), scale.row(by)))
    if top == bottom or left == right:
        canvas.line(_path(scale, [(ax, ay), (bx, by)]), LINE)
        return
    canvas.text(left, top, "." + "-" * (right - left - 1) + ".", LINE, LINE)
    canvas.text(left, bottom, "'" + "-" * (right - left - 1) + "'", LINE, LINE)
    for row in range(top + 1, bottom):
        canvas.text(left, row, "|", LINE, LINE)
        canvas.text(right, row, "|", LINE, LINE)


def _draw_curve(canvas: Canvas, scale: _Scale, curve: list[Point]) -> None:
    """A line, with an arrowhead for a corner such as the tip of an amplifier."""
    straight = len(curve) <= _STRAIGHT
    for piece in zip(curve, curve[1:], strict=False) if straight else [curve]:
        canvas.line(_path(scale, list(piece)), LINE)
    closed = curve[0] == curve[-1]
    for number, (x, y) in enumerate(curve[1:] if closed else curve[1:-1], 1):
        before, after = curve[number - 1], curve[1 if number == len(curve) - 1 else number + 1]
        sides = [scale.x(point[0]) - scale.x(x) for point in (before, after)]
        if all(abs(side) > 3 * ACROSS for side in sides) and sides[0] * sides[1] > 0:
            canvas.text(scale.column(x), scale.row(y), ">" if sides[0] < 0 else "<", LINE, LINE)


def _draw_lead(canvas: Canvas, scale: _Scale, pin: SketchPin) -> None:
    """The line of a pin, up to the outline that is drawn over its end."""
    ex, ey = pin.end
    columns = sorted((scale.column(pin.x), scale.column(ex)))
    rows = sorted((scale.row(pin.y), scale.row(ey)))
    if pin.angle in {0, 180}:
        canvas.text(columns[0], rows[0], "-" * (columns[1] - columns[0] + 1), PIN, LINE)
    else:
        for row in range(rows[0], rows[1] + 1):
            canvas.text(columns[0], row, "|", PIN, LINE)


def _label_pin(canvas: Canvas, scale: _Scale, pin: SketchPin, sketch: Sketch) -> None:
    """Number outside, name inside, and a small circle for an inverted pin."""
    ex, ey = pin.end
    column, row = scale.column(pin.x), scale.row(pin.y)
    inner, inner_row = scale.column(ex), scale.row(ey)
    if pin.angle in {0, 180}:
        away = -1 if pin.angle == 0 else 1
        if sketch.numbers:
            start = column - len(pin.number) - 1 if away < 0 else column + 2
            canvas.text(start, row, pin.number, NUMBER, NUMBER)
        if pin.inverted:
            canvas.text(inner + away, row, "o", PIN, PIN)
        if sketch.names and pin.name:
            start = inner + 2 if away < 0 else inner - 1 - len(pin.name)
            _write(canvas, start, row, pin.name)
        return
    if pin.inverted:
        canvas.text(inner, inner_row + (1 if pin.angle == 90 else -1), "o", PIN, PIN)
    room = [(column + 1 + offset, row) for offset in range(len(pin.number))]
    if sketch.numbers and pin.length and not any(cell in canvas.cells for cell in room):
        canvas.text(column + 1, row, pin.number, NUMBER, NUMBER)
    if sketch.names and pin.name:
        inside = inner_row + (-1 if pin.angle == 90 else 1)
        _write(canvas, inner - (len(pin.name) - 1) // 2, inside, pin.name)


def _write(canvas: Canvas, column: int, row: int, name: str) -> None:
    """A pin name, unless it would run into another one or over the outline."""
    cells = [(column + offset, row) for offset in range(-1, len(name) + 1)]
    if all(cell not in canvas.cells for cell in cells):
        canvas.text(column, row, name, NAME, NAME)


def draw_sketch(sketch: Sketch, columns: int, rows: int) -> Canvas | None:
    """The drawing with its tones as ``LINE``, ``PIN``, ``NUMBER`` or ``NAME``.

    A symbol that is too tall ends with dots, and None means that it is too wide.
    """
    found = _fit(sketch, columns, rows)
    if found is None:
        return None
    scale, high = found
    canvas = Canvas(columns, min(rows, high))
    for pin in sketch.pins:
        _draw_lead(canvas, scale, pin)
    for curve in sketch.curves:
        _draw_curve(canvas, scale, curve)
    for box in sketch.boxes:
        _draw_box(canvas, scale, box)
    for pin in sketch.pins:
        _label_pin(canvas, scale, pin, sketch)
    if high > rows:
        used = [column for column, _row in canvas.cells]
        for column in range(columns):
            canvas.cells.pop((column, rows - 1), None)
        canvas.text((min(used) + max(used)) // 2, rows - 1, "...", NUMBER, NAME)
    return canvas
