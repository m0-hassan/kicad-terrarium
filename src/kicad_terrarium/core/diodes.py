"""Which pin of a diode is its cathode, and which of its pads has the mark for it.

In a symbol, the triangle points at the cathode. Some symbols from the web contradict their own
drawing with the names of the pins, but hide these names, so whoever wires the part follows the
drawing. On a board, the silkscreen is longer or closed at the end where the cathode goes.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from itertools import combinations, pairwise, permutations, product

from kicad_terrarium.core.definitions import pin_numbers
from kicad_terrarium.core.discover import is_hidden
from kicad_terrarium.core.footprints import read_footprint
from kicad_terrarium.core.measures import numbers
from kicad_terrarium.core.pads import is_printed, printed_places
from kicad_terrarium.core.sexpr import Node, SExprError, parse

ANODE = frozenset({"A", "ANODE"})
CATHODE = frozenset({"K", "C", "CATHODE"})

Point = tuple[float, float]

_NEAR = 0.3
_STRAIGHT = 0.01
_MOST_LINES = 200
_LEANS = 0.1


def _point(form: Node | None) -> Point:
    x, y = numbers(form, 2)
    return round(x, 3), round(y, 3)


def _joined(edges: set[frozenset[Point]]) -> set[frozenset[Point]]:
    """The lines, and also as one what goes straight on where two of them meet."""
    found, latest = set(edges), set(edges)
    while latest and len(found) <= _MOST_LINES:
        longer = set()
        for line, other in product(latest, found):
            if len(line & other) == 1:
                [(x, y)], [(x0, y0)], [(x1, y1)] = line & other, line - other, other - line
                before, after = (x - x0, y - y0), (x1 - x, y1 - y)
                turn = before[0] * after[1] - before[1] * after[0]
                if abs(turn) < _STRAIGHT < before[0] * after[0] + before[1] * after[1]:
                    longer.add(frozenset({(x0, y0), (x1, y1)}))
        latest = longer - found
        found |= latest
    return found


def _edges(parts: list[Node]) -> set[frozenset[Point]]:
    """The straight lines of a symbol. KiCad closes an area that has a color inside."""
    found = set()
    for line in (line for part in parts for line in part.all("polyline")):
        corners = [_point(point) for points in line.all("pts") for point in points.all("xy")]
        fill = line.first("fill")
        if fill is not None and fill.value_of("type") not in {None, "none"}:
            corners += corners[:1]
        found |= {frozenset(ends) for ends in pairwise(corners)}
    return _joined({edge for edge in found if len(edge) == 2})


def _triangles(edges: set[frozenset[Point]]) -> Iterator[tuple[Point, ...]]:
    meeting: dict[Point, set[Point]] = {}
    for first, second in edges:
        meeting.setdefault(first, set()).add(second)
        meeting.setdefault(second, set()).add(first)
    for corner, others in meeting.items():
        for second, third in combinations(sorted(others), 2):
            if corner < second and third in meeting[second]:
                yield corner, second, third


def _end_it_points_at(triangle: tuple[Point, ...], start: Point, end: Point) -> Point | None:
    """Where a triangle points that lies across the way from one pin to the other."""
    long = ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5
    if not long:
        return None
    across, up = (end[0] - start[0]) / long, (end[1] - start[1]) / long
    places = []
    for x, y in triangle:
        right, over = x - start[0], y - start[1]
        places.append((right * across + over * up, over * across - right * up))
    for tip, first, second in permutations(places):
        is_level = abs(first[0] - second[0]) < _NEAR and abs(first[1] + second[1]) < _NEAR
        is_flat = abs(tip[0] - first[0]) < _NEAR
        if abs(tip[1]) < _NEAR < first[1] and is_level and not is_flat and 0 < tip[0] < long:
            return end if tip[0] > first[0] else start
    return None


def _named(pins: dict[str, str]) -> str | None:
    """The cathode by the names. One name is enough if the other pin has none."""
    for number, other in permutations(pins):
        names = pins[number].upper(), pins[other].upper()
        if names != ("", "") and names[0] in {*CATHODE, ""} and names[1] in {*ANODE, ""}:
            return number
    return None


def cathode_of(block: str) -> str | None:
    """The number of the pin, or nothing if the symbol doesn't make it clear.

    That is so for a part with other than two pins, for one with two triangles that point both
    ways, and for a drawing that contradicts names which everybody can see.
    """
    symbol = parse(block, "symbol", everything=True)
    parts = [symbol, *symbol.all("symbol")]
    ends, names = {}, {}
    for pin in (pin for part in parts for pin in part.all("pin")):
        for number in pin_numbers(pin.value_of("number") or ""):
            ends[number], names[number] = pin.first("at"), (pin.value_of("name") or "").strip("~")
    if len(ends) != 2:
        return None
    named, (first, second) = _named(names), ends
    try:
        start, end, edges = _point(ends[first]), _point(ends[second]), _edges(parts)
    except SExprError:
        return named
    triangles = _triangles(edges) if len(edges) <= _MOST_LINES else ()
    found = {_end_it_points_at(triangle, start, end) for triangle in triangles} - {None}
    if len(found) != 1:
        return None if found else named
    drawn, shown = first if start in found else second, symbol.first("pin_names")
    if named not in {None, drawn} and not (shown is not None and is_hidden(shown)):
        return None
    return drawn


def _middle_of(pads: list[Node]) -> Point:
    places = [_point(pad.first("at")) for pad in pads]
    return sum(x for x, _y in places) / len(places), sum(y for _x, y in places) / len(places)


def _lean(text: str) -> float:
    """How far the silkscreen of a footprint is off the middle, as a share of the way to a pad.

    Below zero it is nearer to pad 1. A long line counts more than a short one.
    """
    footprint = read_footprint(text, everything=True)
    pads = [[pad for pad in footprint.all("pad") if pad.text() == name] for name in ("1", "2")]
    if not all(pads):
        return 0
    (ax, ay), (bx, by) = map(_middle_of, pads)
    half = math.dist((ax, ay), (bx, by)) / 2
    long = off = 0.0
    for line in footprint.all("fp_line", "fp_arc", "fp_poly") if half else ():
        if not is_printed(line):
            continue
        corners = [
            _point(node) for node in line.walk() if node.head in {"start", "mid", "end", "xy"}
        ]
        for (x0, y0), (x1, y1) in pairwise(corners):
            size = math.dist((x0, y0), (x1, y1))
            right, down = (x0 + x1 - ax - bx) / 2, (y0 + y1 - ay - by) / 2
            long += size
            off += size * (right * (bx - ax) + down * (by - ay)) / (2 * half * half)
    return off / long if long else 0


def is_marked_alike(footprint: str, other: str) -> bool:
    """Whether two versions of a diode's footprint have the mark for the cathode at the same pad.

    KiCad has drawn many of them anew over the years, but always with the mark on the same side.
    One with a number that can't be read is like no other.
    """
    try:
        if printed_places(footprint) == printed_places(other):
            return True
        one, two = _lean(footprint), _lean(other)
    except SExprError:
        return False
    return min(abs(one), abs(two)) > _LEANS and (one < 0) == (two < 0)
