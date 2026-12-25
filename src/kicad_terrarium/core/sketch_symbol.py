"""What a small drawing has to know about a symbol: its lines, its pins and a few words."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from kicad_terrarium.core.discover import is_hidden, symbol_name
from kicad_terrarium.core.extract import SymbolDefinition
from kicad_terrarium.core.measures import numbers
from kicad_terrarium.core.sexpr import Node, parse
from kicad_terrarium.core.strokes import Fill, Point

Side = Literal["left", "right", "above", "below"]

_SIDES: dict[int, Side] = {0: "left", 90: "below", 180: "right", 270: "above"}
_INWARD: dict[Side, Point] = {"left": (1, 0), "right": (-1, 0), "above": (0, -1), "below": (0, 1)}
_UNIT = re.compile(r".*_(\d+)_(\d+)")
_OVERLINED = re.compile(r"~\{([^}]*)\}")
_RAISED = re.compile(r"[_^]\{([^}]*)\}")
_DEEPEST = 20
_POINTS_OF_AN_ARC = 96
_POINTS_OF_A_CIRCLE = 144
_FILLS = {"background": Fill.TINT, "outline": Fill.SOLID}
_CLOSED = 0.05


@dataclass(frozen=True)
class SketchPin:
    """A pin with its free end at (x, y), in millimetres. The y axis points up."""

    x: float
    y: float
    side: Side
    length: float
    name: str
    number: str
    inverted: bool

    @property
    def is_beside(self) -> bool:
        """Whether it is beside the body, and not above or below it."""
        return self.side in {"left", "right"}

    @property
    def end(self) -> Point:
        """Where it meets the body."""
        across, up = _INWARD[self.side]
        return self.x + across * self.length, self.y + up * self.length


@dataclass(frozen=True)
class Outline:
    """The points of a line, so close together that a round one has no corners."""

    points: list[Point]
    fill: Fill
    smooth: bool = False
    is_box: bool = False


@dataclass
class Sketch:
    """What a preview shows of a symbol: its first unit, and what the library says about it."""

    lines: list[Outline] = field(default_factory=list)
    pins: list[SketchPin] = field(default_factory=list)
    names: bool = True
    numbers: bool = True
    units: int = 1
    pin_count: int = 0
    description: str = ""
    footprint: str = ""

    def pins_at(self, side: Side) -> list[SketchPin]:
        """The pins of one side, from the top or from the left."""
        pins = [pin for pin in self.pins if pin.side == side]
        return sorted(pins, key=lambda pin: -pin.y if pin.is_beside else pin.x)


def _point(form: Node | None) -> Point:
    x, y = numbers(form, 2)
    return x, y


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
    steps = _POINTS_OF_AN_ARC
    angles = [first + turn * i / steps for i in range(steps + 1)]
    return [(x + radius * math.cos(angle), y + radius * math.sin(angle)) for angle in angles]


def _circle(middle: Point, radius: float) -> list[Point]:
    angles = [math.tau * i / _POINTS_OF_A_CIRCLE for i in range(_POINTS_OF_A_CIRCLE + 1)]
    x, y = middle
    return [(x + radius * math.cos(angle), y + radius * math.sin(angle)) for angle in angles]


def _bezier(points: list[Point]) -> list[Point]:
    """Points along the curve that four points describe."""
    curve = []
    for step in range(_POINTS_OF_AN_ARC + 1):
        t = step / _POINTS_OF_AN_ARC
        shares = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t**2 * (1 - t), t**3
        x, y = (sum(p[i] * share for p, share in zip(points, shares, strict=True)) for i in (0, 1))
        curve.append((x, y))
    return curve


def _fill(item: Node, points: list[Point]) -> Fill:
    """What is inside a line in KiCad. What goes all the way around gets at least a tint."""
    fill = item.first("fill")
    around = len(points) > 3 and math.dist(points[0], points[-1]) < _CLOSED
    named = _FILLS.get(fill.value_of("type") or "") if fill is not None else None
    return named or (Fill.TINT if around else Fill.NOTHING)


def _add_lines(sketch: Sketch, unit: Node) -> None:
    for item in unit.children:
        smooth = False
        if item.head == "rectangle":
            (left, top), (right, bottom) = _point(item.first("start")), _point(item.first("end"))
            points = [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
        elif item.head in {"polyline", "bezier"}:
            corners = item.first("pts")
            points = [_point(xy) for xy in corners.all("xy")] if corners is not None else []
            smooth = item.head == "bezier" and len(points) == 4
            points = _bezier(points) if smooth else points
        elif item.head == "circle":
            [radius] = numbers(item.first("radius"), 1)
            points, smooth = _circle(_point(item.first("center")), radius), True
        elif item.head == "arc":
            start, middle, end = (_point(item.first(head)) for head in ("start", "mid", "end"))
            points = _arc(start, middle, end)
            smooth = len(points) > 3
        else:
            continue
        if points:
            is_box = item.head == "rectangle"
            sketch.lines.append(Outline(points, _fill(item, points), smooth, is_box))


def _pin(node: Node) -> SketchPin:
    x, y, angle = numbers(node.first("at"), 3)
    [length] = numbers(node.first("length"), 1)
    name = _RAISED.sub(r"\1", _OVERLINED.sub(r"/\1", node.value_of("name") or ""))
    return SketchPin(
        x,
        y,
        _SIDES[round(angle) % 360 // 90 * 90],
        length,
        "" if name == "~" else name,
        node.value_of("number") or "",
        "inverted" in (node.text(1) or ""),
    )


def read_sketch(name: str, definitions: Mapping[str, SymbolDefinition]) -> Sketch:
    """The first unit of a symbol, drawn by its parent if it only changes the fields."""
    fields: dict[str, str] = {}
    for _depth in range(_DEEPEST):
        symbol = parse(definitions[name].block, "symbol", everything=True)
        for item in symbol.all("property"):
            if item.text(1) not in {None, "", "~"}:
                fields.setdefault(item.text() or "", item.text(1) or "")
        parent = symbol.value_of("extends")
        if parent is None:
            break
        name = symbol_name(parent)
    names, numbers = symbol.first("pin_names"), symbol.first("pin_numbers")
    sketch = Sketch(
        names=names is None or not is_hidden(names),
        numbers=numbers is None or not is_hidden(numbers),
        description=fields.get("Description") or fields.get("ki_description") or "",
        footprint=fields.get("Footprint", ""),
    )
    units = set()
    for part in symbol.all("symbol"):
        found = _UNIT.fullmatch(part.text() or "")
        unit, style = (int(found[1]), int(found[2])) if found else (0, 0)
        if style > 1:
            continue
        units.add(unit)
        sketch.pin_count += len(part.all("pin"))
        if unit <= 1:
            _add_lines(sketch, part)
            sketch.pins += [_pin(pin) for pin in part.all("pin") if not is_hidden(pin)]
    sketch.units = max(1, len(units - {0}))
    return sketch
