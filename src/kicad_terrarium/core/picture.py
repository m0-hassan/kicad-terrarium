"""Paint the lines of a drawing as a small picture, for a terminal that can show one.

One byte says what a pixel is: nothing, the inside of a body, or how much of it a line covers, and
on which ground. The file has the same bytes, with a list of the colors that they stand for.
"""

from __future__ import annotations

import math
import struct
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

from kicad_terrarium.core.strokes import Canvas, Fill, Point, Stroke

Color = tuple[int, int, int]

_INSIDE = 1
_FIRST = 2
_LEVELS = 32
_THIN = 9
_CLOSE = 2.5
_LEVEL = 0.01
_SOLID = 255


@dataclass(frozen=True)
class CellSize:
    """How many pixels a character is wide and high."""

    width: int
    height: int

    @property
    def tall(self) -> float:
        """How high it is, compared with twice its width."""
        return self.height / (2 * self.width)


@dataclass(frozen=True)
class Inks:
    """The color of the lines of each tone, and of the inside of a body with its opacity to 255."""

    lines: tuple[Color, ...]
    inside: Color
    opacity: int


@dataclass(frozen=True)
class Picture:
    """A PNG that covers these cells of a drawing exactly. The first ones can be negative."""

    column: int
    row: int
    columns: int
    rows: int
    png: bytes


def _is_inside(value: int) -> bool:
    return value == _INSIDE or (value >= _FIRST and (value - _FIRST) // _LEVELS % 2 == 1)


def _level(value: int) -> int:
    return (value - _FIRST) % _LEVELS + 1 if value >= _FIRST else 0


def _ink(tone: int, inside: bool, level: int) -> int:
    return _FIRST + (2 * tone + inside) * _LEVELS + level - 1


def _palette(inks: Inks) -> list[tuple[int, int, int, int]]:
    """Red, green, blue and opacity for every value that a pixel can have."""
    ground = inks.opacity / _SOLID
    colors = [(0, 0, 0, 0), (*inks.inside, inks.opacity)]
    for line in inks.lines:
        for under in (0.0, ground):
            for level in range(1, _LEVELS + 1):
                cover = level / _LEVELS
                rest = under * (1 - cover)
                red, green, blue = (
                    round((a * cover + b * rest) / (cover + rest))
                    for a, b in zip(line, inks.inside, strict=True)
                )
                colors.append((red, green, blue, round((cover + rest) * _SOLID)))
    return colors


class _Sheet:
    """The pixels while they are painted. Later lines cover earlier ones."""

    def __init__(self, width: int, height: int, thickness: int, tones: int) -> None:
        self.width, self.height, self.thickness = width, height, thickness
        self.pixels = bytearray(width * height)
        self.solid = [
            bytes(_ink(tone, _is_inside(value), _LEVELS) for value in range(256))
            for tone in range(tones)
        ]

    def fill(self, points: Sequence[Point], value: int) -> None:
        """The area that a line goes around, by the pixels whose middle lies in it."""
        crossings: dict[int, list[float]] = {}
        for (ax, ay), (bx, by) in pairwise([*points, points[0]]):
            top, bottom = sorted((ay, by))
            for y in range(max(0, math.ceil(top - 0.5)), min(self.height, math.ceil(bottom - 0.5))):
                place = ax + (y + 0.5 - ay) * (bx - ax) / (by - ay)
                crossings.setdefault(y, []).append(place)
        for y, places in crossings.items():
            places.sort()
            for left, right in zip(places[::2], places[1::2], strict=True):
                first, last = max(0, round(left)), min(self.width, round(right))
                if first < last:
                    start = y * self.width
                    self.pixels[start + first : start + last] = bytes([value]) * (last - first)

    def bar(self, start: Point, end: Point, tone: int) -> None:
        """A level or upright line. It ends half its thickness later, so that corners are full."""
        half = self.thickness / 2
        left, right = sorted((start[0], end[0]))
        top, bottom = sorted((start[1], end[1]))
        first, last = max(0, round(left - half)), min(self.width, round(right + half))
        for y in range(max(0, round(top - half)), min(self.height, round(bottom + half))):
            row = slice(y * self.width + first, y * self.width + last)
            self.pixels[row] = self.pixels[row].translate(self.solid[tone])

    def curve(self, points: Sequence[Point], tone: int) -> None:
        """Any other line, with soft edges. Where it meets itself it doesn't get darker."""
        cover: dict[int, float] = {}
        for start, end in pairwise(points):
            self._touch(start, end, cover)
        for place, share in cover.items():
            level, there = math.ceil(min(1.0, share) * _LEVELS), self.pixels[place]
            if level >= _level(there):
                self.pixels[place] = _ink(tone, _is_inside(there), level)

    def _touch(self, start: Point, end: Point, cover: dict[int, float]) -> None:
        """How much of each pixel along one piece it covers, by the distance to its middle."""
        (ax, ay), across, down = start, end[0] - start[0], end[1] - start[1]
        length = across * across + down * down
        reach = self.thickness / 2 + 0.5
        top, bottom = sorted((ay, end[1]))
        for y in range(max(0, int(top - reach)), min(self.height, int(bottom + reach) + 1)):
            middle = y + 0.5
            ways = [0.0, 1.0]
            if down:
                ways = sorted((middle + side * 1.5 * reach - ay) / down for side in (-1, 1))
                ways = [min(1.0, max(0.0, way)) for way in ways]
            left, right = sorted(ax + way * across for way in ways)
            for x in range(max(0, int(left - reach)), min(self.width, int(right + reach) + 1)):
                dx, dy = x + 0.5 - ax, middle - ay
                way = (dx * across + dy * down) / length if length else 0.0
                way = min(1.0, max(0.0, way))
                share = reach - math.hypot(dx - way * across, dy - way * down)
                place = y * self.width + x
                if share > cover.get(place, 0.0):
                    cover[place] = share

    def png(self, palette: Sequence[tuple[int, int, int, int]]) -> bytes:
        """The picture as a file with these colors. A row like the one above it only says so."""
        rows, above = bytearray(), bytearray()
        for start in range(0, len(self.pixels), self.width):
            row = self.pixels[start : start + self.width]
            rows += b"\2" + bytes(self.width) if row == above else b"\0" + row
            above = row
        chunks = {
            b"IHDR": struct.pack(">IIBBBBB", self.width, self.height, 8, 3, 0, 0, 0),
            b"PLTE": b"".join(bytes(color[:3]) for color in palette),
            b"tRNS": bytes(color[3] for color in palette),
            b"IDAT": zlib.compress(rows),
            b"IEND": b"",
        }
        return b"\x89PNG\r\n\x1a\n" + b"".join(
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
            for kind, data in chunks.items()
        )


def _aligned(points: Sequence[Point], shift: float) -> list[Point]:
    """The ends of level and upright pieces, moved to where such a line covers whole pixels.

    That is between two pixels, or with a ``shift`` of a half in the middle of one.
    """
    ends = {
        place
        for place, ((ax, ay), (bx, by)) in enumerate(pairwise(points))
        if min(abs(ax - bx), abs(ay - by)) < _LEVEL
    }
    return [
        (math.floor(x - shift + 0.5) + shift, math.floor(y - shift + 0.5) + shift)
        if {place - 1, place} & ends
        else (x, y)
        for place, (x, y) in enumerate(points)
    ]


def _thinned(points: Sequence[Point]) -> list[Point]:
    """A curve without the points that are too close together to change what can be seen."""
    kept = [points[0]]
    for point in points[1:-1]:
        if math.dist(kept[-1], point) >= _CLOSE:
            kept.append(point)
    return [*kept, points[-1]]


def _around(strokes: Sequence[Stroke], size: CellSize, half: float) -> tuple[int, int, int, int]:
    """The first and the last column and row that the lines touch, the last ones not included."""
    across, down = zip(*(point for stroke in strokes for point in stroke.points), strict=True)
    beside, above = half / size.width, half / size.height
    return (
        math.floor(min(across) - beside),
        math.ceil(max(across) + beside),
        math.floor(min(down) - above),
        math.ceil(max(down) + above),
    )


def paint(canvas: Canvas, size: CellSize, inks: Inks) -> Picture:
    """The lines of a drawing that has some, without its texts.

    Level and upright lines cover whole pixels, so that their edges are clean and all of them
    are equally thick.
    """
    thickness = max(1, round(size.width / _THIN))
    left, right, top, bottom = _around(canvas.strokes, size, thickness / 2)
    left, right = max(left, -1), min(right, canvas.columns + 1)
    top = max(top, -1)
    right, bottom = max(left + 1, right), max(top + 1, min(bottom, canvas.reach))
    sheet = _Sheet(
        (right - left) * size.width, (bottom - top) * size.height, thickness, len(inks.lines)
    )

    def place(stroke: Stroke) -> list[Point]:
        points = [((x - left) * size.width, (y - top) * size.height) for x, y in stroke.points]
        return _thinned(points) if stroke.smooth else _aligned(points, thickness % 2 / 2)

    placed = [(place(stroke), stroke) for stroke in canvas.strokes]
    for points, stroke in sorted(placed, key=lambda item: item[1].fill.value):
        if stroke.fill is not Fill.NOTHING:
            tinted = stroke.fill is Fill.TINT
            sheet.fill(points, _INSIDE if tinted else _ink(int(stroke.tone), False, _LEVELS))
    for points, stroke in sorted(placed, key=lambda item: -item[1].tone):
        if stroke.smooth:
            sheet.curve(points, int(stroke.tone))
            continue
        for start, end in pairwise(points):
            if start[0] == end[0] or start[1] == end[1]:
                sheet.bar(start, end, int(stroke.tone))
            else:
                sheet.curve((start, end), int(stroke.tone))
    return Picture(left, top, right - left, bottom - top, sheet.png(_palette(inks)))
