"""Draw lines with characters: box characters where they are straight, fine dots elsewhere.

A character has dots for two columns and four rows, which lie nearly the same way apart. A line
that goes around something looks the same all the way: if one side leans or bends, all of it is
dotted. What is hardly larger than a character, such as an arrowhead, becomes one.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from itertools import chain, pairwise

from kicad_terrarium.core.strokes import (
    ACROSS,
    DOWN,
    PLAIN_DOTS,
    Cell,
    Fill,
    Point,
    Round,
    Stroke,
    limits,
    round_shape,
)

Place = tuple[int, int]

_LEFT, _DOWN, _RIGHT, _UP = 1, 2, 4, 8
_LEVEL, _UPRIGHT = _LEFT | _RIGHT, _UP | _DOWN
_STEPS = {_LEFT: (-1, 0), _DOWN: (0, 1), _RIGHT: (1, 0), _UP: (0, -1)}
_ACROSS = {_LEFT: _UPRIGHT, _RIGHT: _UPRIGHT, _UP: _LEVEL, _DOWN: _LEVEL}
_BACK = {_LEFT: _RIGHT, _RIGHT: _LEFT, _UP: _DOWN, _DOWN: _UP}
_BOX = " ╴╷┐╶─┌┬╵┘│┤└┴├┼"
_PLAIN_BOX = " -|.--.-|'||'-|+"
_DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
_BLANK = 0x2800
_MARKS = {"▶": ">", "◀": "<", "▲": "^", "▼": "v", "○": "o", "●": "o", "•": "."}

_FLAT = 0.05
_NEAR = 0.1
_WIDEST_MARK, _HIGHEST_MARK = 3.4, 1.7
_WIDEST_SIGN, _HIGHEST_SIGN = 3.8, 1.9
_THIN_HIGH, _THIN_WIDE = 1.2, 1.6
_TIE = 0.06
_MARGIN = 0.3
_FINER = 4
_INSIDE, _MOST_INSIDE = 0.02, 0.2


def _plain_dots(char: int) -> str:
    """What a character of dots looks like if a terminal only has the simplest ones."""
    dots = 0
    for row, pair in enumerate(_DOTS):
        for column, dot in enumerate(pair):
            dots |= bool(char & dot) << (row * ACROSS + column)
    return PLAIN_DOTS[dots]


SIMPLE = str.maketrans(
    _MARKS
    | dict(zip(_BOX[1:], _PLAIN_BOX[1:], strict=True))
    | {chr(_BLANK + char): _plain_dots(char) for char in range(256)}
)


def _is_straight(start: Point, end: Point) -> bool:
    return min(abs(start[0] - end[0]), abs(start[1] - end[1])) < _FLAT


def _is_closed(stroke: Stroke) -> bool:
    return len(stroke.points) > 3 and math.dist(stroke.points[0], stroke.points[-1]) < _NEAR


def _is_point(stroke: Stroke) -> bool:
    left, right, top, bottom = limits(stroke.points)
    return max(right - left, bottom - top) < _NEAR


def _leans(stroke: Stroke) -> bool:
    return stroke.smooth or not all(_is_straight(a, b) for a, b in pairwise(stroke.points))


def _knot(point: Point) -> Place:
    """The same for all points that are close enough to be one."""
    return round(point[0] / _NEAR), round(point[1] / _NEAR)


def _outlines(strokes: Sequence[Stroke]) -> list[set[int]]:
    """Which strokes go around something, each alone or several of them from end to end."""
    around = [{number} for number, stroke in enumerate(strokes) if _is_closed(stroke)]
    alone = set().union(*around)
    ends = {
        number: {_knot(stroke.points[0]), _knot(stroke.points[-1])}
        for number, stroke in enumerate(strokes)
        if number not in alone
    }
    while True:
        met = Counter(knot for knots in ends.values() for knot in knots)
        loose = [n for n, knots in ends.items() if len(knots) < 2 or any(met[k] < 2 for k in knots)]
        if not loose:
            break
        for number in loose:
            del ends[number]
    while ends:
        number, knots = ends.popitem()
        group = {number}
        while more := [other for other, there in ends.items() if there & knots]:
            group.update(more)
            knots = knots.union(*(ends.pop(other) for other in more))
        around.append(group)
    return around


def _tip(corners: Sequence[Point]) -> str:
    """The way of a small triangle: its tip is where two sides of the same length meet."""
    x, y = (sum(point[axis] for point in corners) / len(corners) for axis in (0, 1))

    def difference(tip: Point) -> float:
        sides = [math.hypot(tip[0] - a, 2 * (tip[1] - b)) for a, b in corners if (a, b) != tip]
        return round(max(sides) - min(sides), 3)

    tip = min(corners, key=difference)
    across, down = tip[0] - x, 2 * (tip[1] - y)
    if abs(across) > abs(down):
        return "▶" if across > 0 else "◀"
    return "▼" if down > 0 else "▲"


def _mark(stroke: Stroke) -> tuple[Place, str] | None:
    """The place and the character for a small arrowhead or circle."""
    left, right, top, bottom = limits(stroke.points)
    small = right - left <= _WIDEST_MARK and bottom - top <= _HIGHEST_MARK
    if not small or not _is_closed(stroke):
        return None
    place = math.floor((left + right) / 2), math.floor((top + bottom) / 2)
    if stroke.smooth:
        return place, "○" if stroke.fill is not Fill.SOLID else "•" if right - left < 2 else "●"
    corners = stroke.points[:-1]
    return (place, _tip(corners)) if len(corners) == len(set(corners)) == 3 else None


def _plus_signs(strokes: Sequence[Stroke]) -> dict[int, Place]:
    """The strokes that are half of a plus sign: two short lines that cross in their middle."""
    middles: dict[Point, list[int]] = defaultdict(list)
    for number, stroke in enumerate(strokes):
        if len(stroke.points) == 2 and _is_straight(*stroke.points):
            left, right, top, bottom = limits(stroke.points)
            if right - left < _WIDEST_SIGN and bottom - top < _HIGHEST_SIGN:
                middle = round((left + right) / 2, 1), round((top + bottom) / 2, 1)
                middles[middle].append(number)
    return {
        number: (math.floor(x), math.floor(y))
        for (x, y), pair in middles.items()
        if len(pair) == 2
        for number in pair
    }


def _without_stairs(path: Iterable[Place]) -> list[Place]:
    """A path without the dots that only fill the corner between two others."""
    kept: list[Place] = []
    for dot in path:
        if kept and dot == kept[-1]:
            continue
        if len(kept) > 1:
            (a, b), corner = kept[-2], kept[-1]
            if abs(a - dot[0]) == 1 == abs(b - dot[1]) and corner in ((a, dot[1]), (dot[0], b)):
                kept.pop()
        kept.append(dot)
    return kept


class _Dots:
    """The dots of one stroke, half a column wide and a quarter of a row high.

    The first and the last dots of a shape are chosen so that both of its sides look the same.
    """

    def __init__(self, stroke: Stroke) -> None:
        self.smooth, self.solid = stroke.smooth, stroke.fill is Fill.SOLID
        self.points = [(ACROSS * x, DOWN * y) for x, y in stroke.points]
        left, right, top, bottom = limits(self.points)
        self.middle = (left + right) / 2, (top + bottom) / 2
        self.first = math.floor(left + _MARGIN), math.floor(top + _MARGIN)
        self.last = (
            max(self.first[0], math.ceil(right - _MARGIN) - 1),
            max(self.first[1], math.ceil(bottom - _MARGIN) - 1),
        )

    def _side(self, start: Point, end: Point, axis: int) -> int | None:
        """The one row or column of dots for a straight side. Between two, the outer one."""
        value, wide = start[axis], (ACROSS, DOWN)[axis] / 2
        if self.smooth or abs(value - end[axis]) >= 2 * _FLAT * wide:
            return None
        near = round(value)
        if abs(value - near) < _TIE:
            return near - (value < self.middle[axis])
        return math.floor(value)

    def _between(self, start: Point, end: Point) -> Iterator[Place]:
        """The dots on the way from one point to the next."""
        column, row = (self._side(start, end, axis) for axis in (0, 1))
        far = max(abs(end[0] - start[0]), abs(end[1] - start[1]))
        steps = max(1, math.ceil(far * _FINER))
        for step in range(steps + 1):
            x, y = (
                min(last, max(first, math.floor(a + (b - a) * step / steps + 1e-6)))
                for a, b, first, last in zip(start, end, self.first, self.last, strict=True)
            )
            yield x if column is None else column, y if row is None else row

    def line(self) -> list[Place]:
        sides = [self._between(start, end) for start, end in pairwise(self.points)]
        if self.smooth:
            return _without_stairs(chain(*sides))
        return [dot for side in sides for dot in _without_stairs(side)]

    def area(self) -> Iterator[Place]:
        """The dots inside a filled shape, by their middle."""
        if not self.solid:
            return
        _left, _right, top, bottom = limits(self.points)
        for row in range(math.floor(top), math.ceil(bottom)):
            y = row + 0.5
            places = sorted(
                a + (y - b) * (c - a) / (d - b)
                for (a, b), (c, d) in pairwise([*self.points, self.points[0]])
                if (b <= y) != (d <= y)
            )
            for first, last in zip(places[::2], places[1::2], strict=True):
                for column in range(math.ceil(first - 0.5), math.ceil(last - 0.5)):
                    yield column, row


def _step(away: float, first: float) -> int:
    """Which dot is nearest to a distance from the middle, if the first one is ``first`` away."""
    return max(0, math.floor(away - first + 0.5))


def _quarter(wide: float, high: float, first: float) -> list[Place]:
    """The dots from the top of a circle to its side, counted from its middle.

    Where it is flat, each column has the nearest dot, and where it is steep, each row. A curve
    that runs slightly further inside than its outermost dots has shorter flat ends, which looks
    rounder.
    """
    inside = min(_MOST_INSIDE, _INSIDE * min(wide, high))

    def beside(way: int, long: float, other: float) -> int:
        share = min(1.0, (first + way) / (long - inside))
        return _step((other - inside) * math.sqrt(1 - share**2), first)

    far = math.hypot(wide, high)
    flat = [(x, beside(x, wide, high)) for x in range(int(max(0, wide**2 / far - first)) + 1)]
    steep = [(beside(y, high, wide), y) for y in range(int(max(0, high**2 / far - first)) + 1)]
    (x, y), (last, low) = flat[-1], steep[-1]
    if last > x + 1 or low < y - 1:
        flat.append((min(x + 1, last), max(y - 1, low)))
    return _without_stairs(flat + steep[::-1])


def _ring(shape: Round, solid: bool) -> Iterator[Place]:
    """The dots of a circle, the same on all of its sides.

    That only works if its middle is a dot or lies between four of them.
    """
    middle = shape.middle[0] * ACROSS, shape.middle[1] * DOWN
    places = {
        0.0: [math.floor(value) + 0.5 for value in middle],
        0.5: [float(round(value)) for value in middle],
    }
    first = min((0.5, 0.0), key=lambda way: math.dist(places[way], middle))
    x, y = places[first]
    high = max(first, math.ceil(shape.high * DOWN - first - 0.5 - _TIE) + first)
    wide = first + _step(high * shape.wide * ACROSS / (shape.high * DOWN), first)
    for column, row in _quarter(wide, high, first):
        left, right = math.floor(x - first - column), math.floor(x + first + column)
        for down in {math.floor(y - first - row), math.floor(y + first + row)}:
            for across in range(left, right + 1) if solid else (left, right):
                yield across, down


def _halves(start: float, end: float, corners: tuple[bool, bool]) -> Iterator[tuple[int, int]]:
    """The cells that a line covers, each with 1 for its first half, 2 for its second, or 3.

    At a corner the line starts in the middle of a cell. A free end can fill all of its cell.
    """
    if start > end:
        start, end, corners = end, start, corners[::-1]
    first, last = math.floor(start + 1e-6), math.ceil(end - 1e-6) - 1
    for cell in range(first, max(first, last) + 1):
        begins = cell > first or not corners[0] and start <= cell + 0.25
        ends = cell < last or not corners[1] and end >= cell + 0.75
        before = begins and (corners[1] or end >= cell + 0.25)
        after = ends and (corners[0] or start <= cell + 0.75)
        if before or after:
            yield cell, before + 2 * after


def _flattened(stroke: Stroke) -> tuple[Point, ...]:
    """The points of a stroke, or a single line if what it goes around is as thin as one."""
    left, right, top, bottom = limits(stroke.points)
    if _is_closed(stroke):
        if bottom - top < _THIN_HIGH:
            return (left, (top + bottom) / 2), (right, (top + bottom) / 2)
        if right - left < _THIN_WIDE:
            return ((left + right) / 2, top), ((left + right) / 2, bottom)
    return stroke.points


def _straight_parts(stroke: Stroke) -> Iterator[tuple[Place, int]]:
    """The cells of a straight line, and which of their four halves it covers."""
    points = _flattened(stroke)
    around, last = _is_closed(stroke) and len(points) > 2, len(points) - 2
    for number, ((ax, ay), (bx, by)) in enumerate(pairwise(points)):
        corners = around or number > 0, around or number < last
        if abs(ay - by) <= abs(ax - bx):
            row = math.floor(ay + 1e-6)
            for column, half in _halves(ax, bx, corners):
                yield (column, row), (_LEFT if half & 1 else 0) | (_RIGHT if half & 2 else 0)
        else:
            column = math.floor(ax + 1e-6)
            for row, half in _halves(ay, by, corners):
                yield (column, row), (_UP if half & 1 else 0) | (_DOWN if half & 2 else 0)


def _join(links: dict[Place, int]) -> None:
    """Lead a line that ends right before another one into it."""
    for (column, row), halves in list(links.items()):
        for half, (across, down) in _STEPS.items():
            there = column + across, row + down
            if halves & half and links.get(there, 0) & _ACROSS[half]:
                links[there] |= _BACK[half]


def _rows_of(dots: int, columns: Sequence[int] = (0, 1)) -> list[int]:
    return [row for row in range(DOWN) if any(dots & _DOTS[row][column] for column in columns)]


def _crosses(dots: int, halves: int) -> bool:
    """Whether a dotted outline runs across a line in this cell, and not along it."""
    rows = len(_rows_of(dots))
    return rows < DOWN if halves == _UPRIGHT else rows > 2 and halves == _LEVEL


def _with_line(dots: int, halves: int) -> int:
    """The dots of a cell with those for a straight line that ends there or crosses it."""
    if halves & _LEVEL:
        row = 2 if {2, 3} & set(_rows_of(dots)) else 1
        for half, column in ((_LEFT, 0), (_RIGHT, 1)):
            if halves & half and not {1, 2} & set(_rows_of(dots, [column])):
                dots |= _DOTS[row][column]
    if halves & _UPRIGHT:
        left, right = _rows_of(dots, [0]), _rows_of(dots, [1])
        if halves & _UP:
            tops = min(left, default=DOWN), min(right, default=DOWN)
            for row in range(min(tops)):
                dots |= _DOTS[row][tops[1] <= tops[0]]
        if halves & _DOWN:
            lows = max(left, default=-1), max(right, default=-1)
            for row in range(max(lows) + 1, DOWN):
                dots |= _DOTS[row][lows[1] >= lows[0]]
    return dots


def draw_lines(strokes: Sequence[Stroke]) -> dict[Place, Cell]:
    """The characters for these lines. A lower tone covers a higher one, and a mark covers both."""
    strokes = [stroke for stroke in strokes if not _is_point(stroke)]
    outlines = _outlines(strokes)
    around = set().union(*outlines)
    dotted = {number for number, stroke in enumerate(strokes) if _leans(stroke)}
    dotted = dotted.union(*(outline for outline in outlines if outline & dotted))
    signs = _plus_signs(strokes)
    links: dict[Place, int] = defaultdict(int)
    dots: dict[Place, int] = defaultdict(int)
    tones: dict[Place, float] = {}
    marks: dict[Place, Cell] = {}
    outer: set[Place] = set()
    for number, stroke in sorted(enumerate(strokes), key=lambda item: -item[1].tone):
        mark = (signs[number], "+") if number in signs else _mark(stroke)
        if mark is not None:
            marks[mark[0]] = Cell(mark[1], stroke.tone, 0)
        elif number in dotted:
            shape = _Dots(stroke)
            circle = round_shape(stroke.points) if stroke.smooth else None
            solid = stroke.fill is Fill.SOLID
            line = chain(shape.line(), shape.area()) if circle is None else _ring(circle, solid)
            for column, row in line:
                place = column // ACROSS, row // DOWN
                dots[place] |= _DOTS[row % DOWN][column % ACROSS]
                tones[place] = stroke.tone
                if number in around:
                    outer.add(place)
        else:
            for place, halves in _straight_parts(stroke):
                links[place] |= halves
                tones[place] = stroke.tone
    _join(links)
    cells = {place: Cell(_BOX[halves], tones[place], 0) for place, halves in links.items()}
    for place, some in dots.items():
        halves = links.get(place, 0)
        if halves.bit_count() < 2 or place in outer and _crosses(some, halves):
            cells[place] = Cell(chr(_BLANK + _with_line(some, halves)), tones[place], 0)
    return cells | marks
