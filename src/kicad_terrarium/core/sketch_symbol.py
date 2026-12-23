"""What a small drawing has to know about a symbol: its lines, its pins and a few words."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from kicad_terrarium.core.discover import is_hidden, symbol_name
from kicad_terrarium.core.extract import SymbolDefinition
from kicad_terrarium.core.sexpr import Node, parse
from kicad_terrarium.core.strokes import Point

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


@dataclass
class Sketch:
    """What a preview shows of a symbol: its first unit, and what the library says about it."""

    boxes: list[Box] = field(default_factory=list)
    curves: list[list[Point]] = field(default_factory=list)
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
    angles = [first + turn * i / _POINTS_OF_AN_ARC for i in range(_POINTS_OF_AN_ARC + 1)]
    return [(x + radius * math.cos(angle), y + radius * math.sin(angle)) for angle in angles]


def _circle(middle: Point, radius: float) -> list[Point]:
    angles = [math.tau * i / _POINTS_OF_A_CIRCLE for i in range(_POINTS_OF_A_CIRCLE + 1)]
    x, y = middle
    return [(x + radius * math.cos(angle), y + radius * math.sin(angle)) for angle in angles]


def _add_shapes(sketch: Sketch, unit: Node) -> None:
    for item in unit.children:
        if item.head == "rectangle":
            sketch.boxes.append((_point(item, "start"), _point(item, "end")))
        elif item.head in {"polyline", "bezier"}:
            points = item.first("pts")
            if points is not None:
                sketch.curves.append([(_number(xy), _number(xy, 1)) for xy in points.all("xy")])
        elif item.head == "circle":
            radius = float(item.value_of("radius") or 0)
            sketch.curves.append(_circle(_point(item, "center"), radius))
        elif item.head == "arc":
            ends = (_point(item, head) for head in ("start", "mid", "end"))
            sketch.curves.append(_arc(*ends))


def _pin(node: Node) -> SketchPin:
    place = node.first("at")
    x, y = _point(node, "at")
    angle = round(_number(place, 2)) % 360 if place is not None else 0
    name = _RAISED.sub(r"\1", _OVERLINED.sub(r"/\1", node.value_of("name") or ""))
    return SketchPin(
        x,
        y,
        _SIDES[angle // 90 * 90],
        float(node.value_of("length") or 0),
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
