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

Box = tuple[Point, Point]
Side = Literal["left", "right", "above", "below"]

_SIDES: dict[int, Side] = {0: "left", 90: "below", 180: "right", 270: "above"}
_INWARD: dict[Side, Point] = {"left": (1, 0), "right": (-1, 0), "above": (0, -1), "below": (0, 1)}
_UNIT = re.compile(r".*_(\d+)_(\d+)")
_OVERLINED = re.compile(r"~\{([^}]*)\}")
_RAISED = re.compile(r"[_^]\{([^}]*)\}")
_DEEPEST = 20
_POINTS_OF_AN_ARC = 24
_POINTS_OF_A_CIRCLE = 36
_FINER = 4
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
    smooth: bool
    fill: Fill


@dataclass
class Sketch:
    """What a preview shows of a symbol: its first unit, and what the library says about it.

    ``curves`` are for characters. ``fine`` has the same lines for a picture.
    """

    boxes: list[Box] = field(default_factory=list)
    curves: list[list[Point]] = field(default_factory=list)
    fine: list[Outline] = field(default_factory=list)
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


def _arc(start: Point, middle: Point, end: Point, steps: int = _POINTS_OF_AN_ARC) -> list[Point]:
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
    angles = [first + turn * i / steps for i in range(steps + 1)]
    return [(x + radius * math.cos(angle), y + radius * math.sin(angle)) for angle in angles]


def _circle(middle: Point, radius: float, steps: int = _POINTS_OF_A_CIRCLE) -> list[Point]:
    angles = [math.tau * i / steps for i in range(steps + 1)]
    x, y = middle
    return [(x + radius * math.cos(angle), y + radius * math.sin(angle)) for angle in angles]


def _bezier(points: list[Point], steps: int) -> list[Point]:
    """Points along the curve that four points describe."""
    curve = []
    for step in range(steps + 1):
        t = step / steps
        shares = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t**2 * (1 - t), t**3
        x, y = (sum(p[i] * share for p, share in zip(points, shares, strict=True)) for i in (0, 1))
        curve.append((x, y))
    return curve


def _outline(item: Node, points: list[Point], *, smooth: bool = False) -> Outline:
    """A line as KiCad fills it. What goes all the way around gets at least a tint."""
    fill = item.first("fill")
    around = len(points) > 3 and math.dist(points[0], points[-1]) < _CLOSED
    named = _FILLS.get(fill.value_of("type") or "") if fill is not None else None
    return Outline(points, smooth, named or (Fill.TINT if around else Fill.NOTHING))


def _add_shapes(sketch: Sketch, unit: Node) -> None:
    for item in unit.children:
        if item.head == "rectangle":
            (left, top), (right, bottom) = _point(item.first("start")), _point(item.first("end"))
            sketch.boxes.append(((left, top), (right, bottom)))
            corners = [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
            sketch.fine.append(_outline(item, corners))
        elif item.head in {"polyline", "bezier"}:
            points = item.first("pts")
            if points is not None:
                corners = [_point(xy) for xy in points.all("xy")]
                round_one = item.head == "bezier" and len(corners) == 4
                sketch.curves.append(corners)
                along = _bezier(corners, _FINER * _POINTS_OF_AN_ARC) if round_one else corners
                sketch.fine.append(_outline(item, along, smooth=round_one))
        elif item.head == "circle":
            [radius] = numbers(item.first("radius"), 1)
            middle = _point(item.first("center"))
            sketch.curves.append(_circle(middle, radius))
            along = _circle(middle, radius, _FINER * _POINTS_OF_A_CIRCLE)
            sketch.fine.append(_outline(item, along, smooth=True))
        elif item.head == "arc":
            start, middle, end = (_point(item.first(head)) for head in ("start", "mid", "end"))
            sketch.curves.append(_arc(start, middle, end))
            along = _arc(start, middle, end, _FINER * _POINTS_OF_AN_ARC)
            sketch.fine.append(_outline(item, along, smooth=len(along) > 3))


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
            _add_shapes(sketch, part)
            sketch.pins += [_pin(pin) for pin in part.all("pin") if not is_hidden(pin)]
    sketch.units = max(1, len(units - {0}))
    return sketch
