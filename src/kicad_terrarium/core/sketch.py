"""A symbol as a small drawing in characters, for looking at a part before taking it.

Every drawing follows the same rules, so that all parts look like one family:

- A pin beside the body is 4 characters long and one above or below it 2 rows. Its number is
  outside with a blank before it, and its name is inside with a blank after the outline.
- A box with pins around it is laid out anew: one row for each pin, one blank row between
  groups, and a body that is as wide as the names need. Parts with few pins get a blank row
  between all pins, so that small and medium parts end up about the same size.
- Every other symbol keeps its shape. It is enlarged by a whole number until it is as large as
  a small box, so that its pins still meet the rows.
- Outlines use the characters that ``Canvas.trace`` picks. A sharp corner that points sideways
  is ``<`` or ``>``, and an arrow that is smaller than a character becomes one.
- Texts never touch each other or a line. What doesn't fit is left out, not squeezed.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from kicad_terrarium.core.discover import symbol_name
from kicad_terrarium.core.extract import SymbolDefinition
from kicad_terrarium.core.sexpr import Node, parse
from kicad_terrarium.core.strokes import Canvas, Point

Box = tuple[Point, Point]

COLUMN = 1.27
ROW = 2.54
LINE, PIN, NUMBER, NAME = range(4)
_BEHIND, _MARK = -1, 0.5
LEAD = 4
DROP = 2
TALLEST_SPACED = 11
WIDEST_SHAPE, TALLEST_SHAPE, LARGEST_SHAPE = 23, 9, 4
NARROWEST, NARROWEST_NAMED = 9, 17
_UNIT = re.compile(r".*_(\d+)_(\d+)")
_OVERLINED = re.compile(r"~\{([^}]*)\}")
_RAISED = re.compile(r"[_^]\{([^}]*)\}")
_DEEPEST = 20
_STRAIGHT = 8
_FEW = 10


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
    name = _RAISED.sub(r"\1", _OVERLINED.sub(r"/\1", node.value_of("name") or ""))
    return SketchPin(
        x,
        y,
        angle // 90 * 90,
        float(node.value_of("length") or 0),
        "" if name == "~" else name,
        node.value_of("number") or "",
        "inverted" in (node.text(1) or ""),
    )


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
    sketch.units = max(1, len(units - {0}))
    sketch.description = fields.get("Description") or fields.get("ki_description") or ""
    sketch.footprint = fields.get("Footprint", "")
    return sketch


def _limits(points: Iterable[Point]) -> tuple[float, float, float, float]:
    """Left, right, bottom and top of some points."""
    across, up = zip(*points, strict=True)
    return min(across), max(across), min(up), max(up)


def _side(sketch: Sketch, angle: int) -> list[SketchPin]:
    """The pins of one side, from the top or from the left."""
    pins = [pin for pin in sketch.pins if pin.angle == angle]
    return sorted(pins, key=lambda pin: -pin.y if angle in {0, 180} else pin.x)


def _body(sketch: Sketch) -> tuple[float, float] | None:
    """Left and right of a box that holds the whole part and has its pins around it."""
    if not sketch.boxes or not any(pin.angle in {0, 180} for pin in sketch.pins):
        return None
    left, right, bottom, top = _limits(point for box in sketch.boxes for point in box)
    outline = {0: left, 180: right, 90: bottom, 270: top}
    shapes = [point for curve in sketch.curves for point in curve]
    whole = any(_limits(box) == (left, right, bottom, top) for box in sketch.boxes)
    inside = all(left - ROW < x < right + ROW and bottom - ROW < y < top + ROW for x, y in shapes)
    named = sketch.names and any(pin.name for pin in sketch.pins)
    if sketch.curves and not named and len(sketch.pins) <= _FEW:
        return None
    ends = (
        abs(pin.end[0 if pin.angle in {0, 180} else 1] - outline[pin.angle]) < COLUMN
        for pin in sketch.pins
    )
    return (left, right) if whole and inside and all(ends) else None


@dataclass
class _Chip:
    """The rows and columns of a box with pins, before it is drawn."""

    rows: dict[float, int]
    columns: dict[float, int]
    width: int
    height: int
    named: bool
    numbered: bool
    counted: bool
    longest: int


def _pin_rows(sketch: Sketch, first: int, pitch: int, gap: int) -> dict[float, int]:
    """A row for every height at which there is a pin, with ``gap`` more rows between groups."""
    heights = sorted({pin.y for pin in sketch.pins if pin.angle in {0, 180}}, reverse=True)
    rows: dict[float, int] = {}
    row = first
    for number, y in enumerate(heights):
        if number:
            row += pitch + gap * (heights[number - 1] - y > 1.5 * ROW)
        rows[y] = row
    return rows


def _pin_columns(
    body: tuple[float, float], width: int, texts: dict[float, tuple[int, int]]
) -> dict[float, int]:
    """A column for every vertical pin, near its real place but with room for its text."""
    left, right = body
    places = sorted(texts)
    columns: dict[float, int] = {}
    free = 2
    for x in places:
        wanted = round((x - left) / (right - left) * (width - 1))
        columns[x] = max(wanted, free + texts[x][0])
        free = columns[x] + texts[x][1] + 2
    free = width - 3
    for x in reversed(places):
        columns[x] = min(columns[x], free - texts[x][1])
        free = columns[x] - texts[x][0] - 2
    return columns


def _texts_of_columns(
    sketch: Sketch, *, named: bool, numbered: bool
) -> dict[float, tuple[int, int]]:
    """How many columns the texts of the pins above and below need on each side of the pin."""
    texts: dict[float, tuple[int, int]] = {}
    for pin in sketch.pins:
        if pin.angle in {90, 270}:
            left, right = texts.get(pin.x, (0, 0))
            name = len(pin.name) if named else 0
            number = len(pin.number) if numbered else 0
            texts[pin.x] = max(left, (name - 1) // 2), max(right, name // 2, number)
    return texts


def _short(name: str, longest: int) -> str:
    return name if len(name) <= longest else name[: longest - 2] + ".."


def _lay_out(
    sketch: Sketch, body: tuple[float, float], columns: int, pitch: int, gap: int
) -> _Chip | None:
    """The smallest body in which every text has its place. Only very long names are cut."""
    names = sketch.names
    longest = max((len(pin.name) for pin in sketch.pins), default=0)
    sides = {angle: _side(sketch, angle) for angle in (0, 180, 90, 270)}
    beside: dict[float, list[int]] = {}
    for angle in (0, 180):
        for pin in sides[angle]:
            beside.setdefault(pin.y, [0, 0])[angle // 180] = len(pin.name) if names else 0
    pairs = [(west, east, 3 if west and east else 0) for west, east in beside.values()]
    widest = max(map(sum, pairs), default=0)
    if widest + 5 > columns:
        both = any(space for _west, _east, space in pairs)
        longest = (columns - 8) // 2 if both else columns - 5
        if longest < 5:
            return None
        widest = max(sum((min(w, longest), min(e, longest), space)) for w, e, space in pairs)
    least = NARROWEST_NAMED if widest else NARROWEST
    for named, numbered in ((names, sketch.numbers), (False, sketch.numbers), (False, False)):
        texts = _texts_of_columns(sketch, named=named, numbered=numbered)
        upright = sum(left + right + 2 for left, right in texts.values()) + 3
        width = max(least, widest + 4, upright) | 1
        if width <= columns:
            break
    counted = width > columns
    if counted:
        texts, width = {}, min(columns, max(least, widest + 4) | 1)
    top, bottom = (
        bool(sides[angle]) and (counted or (named and any(pin.name for pin in sides[angle])))
        for angle in (270, 90)
    )
    rows = _pin_rows(sketch, pitch + top, pitch, gap)
    height = max(rows.values()) + pitch - 1 + bottom + 2
    spots = _pin_columns(body, width, texts)
    return _Chip(rows, spots, width, height, named, numbered, counted, longest)


def _numbers_beside(sketch: Sketch, angle: int) -> int:
    """How many columns the pins of one side and their numbers take."""
    pins = _side(sketch, angle)
    if not pins:
        return 0
    return LEAD + (max(len(pin.number) for pin in pins) + 1 if sketch.numbers else 0)


def _draw_outline(canvas: Canvas, left: int, top: int, width: int, height: int) -> None:
    edge = "-" * (width - 2)
    canvas.text(left, top, f".{edge}.", LINE, LINE)
    canvas.text(left, top + height - 1, f"'{edge}'", LINE, LINE)
    for row in range(top + 1, top + height - 1):
        canvas.text(left, row, "|", LINE, LINE)
        canvas.text(left + width - 1, row, "|", LINE, LINE)


def _draw_side_pin(
    canvas: Canvas, pin: SketchPin, row: int, inner: int, outer: int, sketch: Sketch
) -> None:
    """A pin from its number to the body. ``inner`` is the last column before the outline."""
    first, last = sorted((inner, outer))
    canvas.text(first, row, "-" * (last - first + 1), PIN, _BEHIND)
    if pin.inverted:
        canvas.text(inner, row, "o", PIN, PIN)
    if sketch.numbers:
        start = outer - 1 - len(pin.number) if outer <= inner else outer + 2
        canvas.text(start, row, pin.number, NUMBER, NUMBER)


def _draw_chip(sketch: Sketch, body: tuple[float, float], columns: int, rows: int) -> Canvas | None:
    before, after = _numbers_beside(sketch, 0), _numbers_beside(sketch, 180)
    room = columns - before - after
    ends = [bool(_side(sketch, angle)) for angle in (270, 90)]
    chip, whole, length = None, 0, DROP
    for pitch, gap, length in ((2, 1, DROP), (1, 1, DROP), (1, 1, 1), (1, 0, 1)):
        chip = _lay_out(sketch, body, room, pitch, gap)
        if chip is not None and chip.counted:
            length = 0
        whole = chip.height + length * sum(ends) if chip is not None else 0
        if whole <= rows and (pitch == 1 or whole - length * sum(ends) <= TALLEST_SPACED):
            break
    if chip is None:
        return None
    top, below = (length * end for end in ends)
    left = before
    canvas = Canvas(before + chip.width + after, whole)
    _draw_outline(canvas, left, top, chip.width, chip.height)
    right = left + chip.width - 1
    for pin in sketch.pins:
        if pin.angle in {0, 180}:
            row, west = top + chip.rows[pin.y], pin.angle == 0
            inner = left - 1 if west else right + 1
            outer = inner - LEAD + 1 if west else inner + LEAD - 1
            _draw_side_pin(canvas, pin, row, inner, outer, sketch)
            if sketch.names:
                name = _short(pin.name, chip.longest)
                canvas.text(left + 2 if west else right - 1 - len(name), row, name, NAME, NAME)
            continue
        if chip.counted:
            continue
        column, above = left + chip.columns[pin.x], pin.angle == 270
        leads = range(0, top) if above else range(top + chip.height, top + chip.height + below)
        for row in leads:
            canvas.text(column, row, "|", PIN, PIN)
        if pin.inverted:
            canvas.text(column, leads[-1] if above else leads[0], "o", PIN, PIN)
        if chip.numbered:
            canvas.text(column + 1, leads[0] if above else leads[-1], pin.number, NUMBER, NUMBER)
        if chip.named:
            row = top + 1 if above else top + chip.height - 2
            canvas.text(column - (len(pin.name) - 1) // 2, row, pin.name, NAME, NAME)
    if chip.counted:
        for angle, row, place in ((270, top + 1, "above"), (90, top + chip.height - 2, "below")):
            words = f"{len(_side(sketch, angle))} {place}"
            if _side(sketch, angle):
                canvas.text(left + (chip.width - len(words)) // 2, row, words, NUMBER, NUMBER)
    if whole > rows:
        side = [top + chip.rows[pin.y] for pin in sketch.pins if pin.angle in {0, 180}]
        more = sum(row >= rows - 1 for row in side) + len(_side(sketch, 90))
        _cut_off(canvas, rows, left + chip.width // 2, more)
    return canvas


def _cut_off(canvas: Canvas, rows: int, middle: int, more: int) -> None:
    """End a drawing that is too tall, and say how many pins are missing."""
    canvas.rows = rows
    for column, row in list(canvas.cells):
        if row >= rows - 1:
            del canvas.cells[column, row]
    words = f"... {more} more"
    start = max(0, middle - len(words) // 2)
    canvas.columns = max(canvas.columns, start + len(words))
    canvas.text(start, rows - 1, words, NUMBER, NUMBER)


@dataclass(frozen=True)
class _Scale:
    """Millimetres to columns and rows. A point of the pin grid lands in the middle of a cell."""

    size: float
    x0: float
    y0: float
    left: int
    top: int

    def at(self, point: Point) -> Point:
        x = (point[0] - self.x0) / COLUMN * self.size + 0.5 + self.left
        y = (self.y0 - point[1]) / ROW * self.size + 0.5 + self.top
        return x, y

    def cell(self, point: Point) -> tuple[int, int]:
        x, y = self.at(point)
        return math.floor(x + 1e-6), math.floor(y + 1e-6)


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
        left, right, top, bottom = _limits(curve)
        if len(curve) == 2 and right - left < 3.8 and bottom - top < 1.9:
            if min(right - left, bottom - top) < 0.05:
                middle = round((left + right) / 2, 1), round((top + bottom) / 2, 1)
                signs.setdefault(middle, []).append(number)
    crossed = {place: pair for place, pair in signs.items() if len(pair) == 2}
    for x, y in crossed:
        canvas.text(math.floor(x), math.floor(y), "+", LINE, _MARK)
    used = {number for pair in crossed.values() for number in pair}
    return [curve for number, curve in enumerate(curves) if number not in used]


def _draw_winding(canvas: Canvas, points: list[Point]) -> bool:
    """A small half circle, as in a coil: brackets when it stands, a bow when it lies."""
    left, right, top, bottom = _limits(points)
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
    left, right, top, bottom = _limits(points)
    if points[0] == points[-1] and right - left < 3.8 and bottom - top < 1.9:
        if right - left > 0.9:
            mark = "o" if len(points) > _STRAIGHT else _tip(points[:-1])
            middle = math.floor((left + right) / 2), math.floor((top + bottom) / 2)
            canvas.text(*middle, mark, LINE, _MARK)
        return
    if len(points) > _STRAIGHT and _draw_winding(canvas, points):
        return
    points, tip = _without_barbs(points)
    canvas.trace(points, LINE, LINE)
    if tip is not None:
        mark = _arrow(tip[0] - points[0][0], tip[1] - points[0][1])
        canvas.text(math.floor(tip[0]), math.floor(tip[1]), mark, LINE, _MARK)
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
            canvas.text(column, row, "<" if sides[0] > 0 else ">", LINE, _MARK)


@dataclass
class _Shape:
    """Where the outline and the pins of a free shape end up, before it is drawn."""

    scale: _Scale
    first: tuple[int, int]
    last: tuple[int, int]
    steps: dict[SketchPin, int]
    right: int
    top: int
    bottom: int


def _label(pin: SketchPin, sketch: Sketch) -> tuple[str, str]:
    """The number and the name that stand beside the end of a pin above or below a shape."""
    return pin.number if sketch.numbers else "", pin.name if sketch.names else ""


def _stairs(sketch: Sketch, scale: _Scale, angle: int) -> dict[SketchPin, int]:
    """How many rows each pin of one side is longer, so that no pin crosses a label.

    Every label stands to the right of its pin. Where the next pin is in the way, the
    label steps outward until that one has ended.
    """
    steps: dict[SketchPin, int] = {}
    placed: list[tuple[int, int]] = []
    for pin in reversed(_side(sketch, angle)):
        column = scale.cell(pin.end)[0]
        end = column + len(" ".join(filter(None, _label(pin, sketch))))
        steps[pin] = max((step + 1 for other, step in placed if column < other <= end), default=0)
        placed.append((column, steps[pin]))
    return steps


def _plan_shape(sketch: Sketch, limits: tuple[float, float, float, float], size: float) -> _Shape:
    left, right, bottom, top = limits
    y0 = next((pin.y for pin in (*_side(sketch, 0), *_side(sketch, 180))), 0.0)
    x0 = next((pin.x for pin in (*_side(sketch, 270), *_side(sketch, 90))), 0.0)
    flat = _Scale(size, x0, y0, 0, 0)
    first, last = flat.cell((left, top)), flat.cell((right, bottom))
    above, below = _stairs(sketch, flat, 270), _stairs(sketch, flat, 90)
    before, after = _numbers_beside(sketch, 0), _numbers_beside(sketch, 180)
    head = DROP + max(above.values()) if above else 0
    foot = DROP + max(below.values()) if below else 0
    scale = _Scale(size, x0, y0, before - first[0], head - first[1])
    width, height = last[0] - first[0], last[1] - first[1]
    steps = {**above, **below}
    labels = (
        scale.cell(pin.end)[0] + len(" ".join(filter(None, _label(pin, sketch)))) + 1
        for pin in steps
    )
    return _Shape(
        scale,
        (before, head),
        (before + width, head + height),
        steps,
        max((before + width + 1 + after, *labels)),
        head,
        head + height + 1 + foot,
    )


def _choose_shape(
    sketch: Sketch, limits: tuple[float, float, float, float], columns: int, rows: int
) -> _Shape | None:
    """The largest whole enlargement that keeps the shape as small as its family.

    A shape that is too tall for the page is cut off. One that is too wide is halved,
    unless two of its pins would meet.
    """
    wide, high = (limits[1] - limits[0]) / COLUMN, (limits[3] - limits[2]) / ROW
    for size in range(LARGEST_SHAPE, 0, -1):
        if size > 1 and (wide * size >= WIDEST_SHAPE or high * size >= TALLEST_SHAPE):
            continue
        shape = _plan_shape(sketch, limits, size)
        if shape.right <= columns and (size == 1 or shape.bottom <= rows):
            return shape
    shape = _plan_shape(sketch, limits, 0.5)
    cells = {(pin.angle, shape.scale.cell(pin.end)) for pin in sketch.pins}
    apart = len(cells) == len({(pin.angle, pin.end) for pin in sketch.pins})
    return shape if apart and shape.right <= columns else None


def _draw_shape(sketch: Sketch, columns: int, rows: int) -> Canvas | None:
    points = [point for item in (*sketch.curves, *sketch.boxes) for point in item]
    points = points or [pin.end for pin in sketch.pins]
    shape = _choose_shape(sketch, _limits(points), columns, rows) if points else None
    if shape is None:
        return None
    canvas = Canvas(shape.right, shape.bottom)
    scale, first, last = shape.scale, shape.first, shape.last
    for pin in sketch.pins:
        column, row = scale.cell(pin.end)
        if pin.angle in {0, 180}:
            west = pin.angle == 0
            inner = min(column, last[0]) if west else max(column, first[0])
            outer = first[0] - LEAD if west else last[0] + LEAD
            _draw_side_pin(canvas, pin, row, inner, outer, sketch)
            continue
        step = DROP + shape.steps[pin]
        end = first[1] - step if pin.angle == 270 else last[1] + step
        for lead in range(min(row, end), max(row, end) + 1):
            canvas.text(column, lead, "|", PIN, _BEHIND)
        number, name = _label(pin, sketch)
        canvas.text(column + 1, end, number, NUMBER, NUMBER)
        canvas.text(column + 1 + (len(number) + 1 if number else 0), end, name, NAME, NAME)
    for box in sketch.boxes:
        _draw_box(canvas, scale, box)
    curves = [[scale.at(point) for point in curve] for curve in sketch.curves if len(curve) > 1]
    for curve in _draw_plus_signs(canvas, _join_quarters(curves)):
        _draw_curve(canvas, curve)
    for pin in sketch.pins:
        if sketch.names and pin.angle in {0, 180}:
            column, row = scale.cell(pin.end)
            start = column + 2 if pin.angle == 0 else column - 1 - len(pin.name)
            _write(canvas, start, row, pin.name)
    if canvas.rows > rows:
        side = [scale.cell(pin.end)[1] for pin in sketch.pins if pin.angle in {0, 180}]
        more = sum(row >= rows - 1 for row in side) + len(_side(sketch, 90))
        _cut_off(canvas, rows, (first[0] + last[0]) // 2, more)
    return canvas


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
        _draw_outline(canvas, left, top, right - left + 1, bottom - top + 1)


def _write(canvas: Canvas, column: int, row: int, text: str) -> None:
    """Write a name inside a shape if it stays clear of everything."""
    around = range(column - 1, column + len(text) + 1)
    if column >= 0 and not any((place, row) in canvas.cells for place in around):
        canvas.text(column, row, text, NAME, NAME)


def draw_sketch(sketch: Sketch, columns: int, rows: int) -> Canvas | None:
    """The drawing with its tones as ``LINE``, ``PIN``, ``NUMBER`` or ``NAME``.

    A part with too many rows ends with dots, and None means that it is too wide.
    """
    body = _body(sketch)
    if body is not None:
        return _draw_chip(sketch, body, columns, rows)
    return _draw_shape(sketch, columns, rows)
