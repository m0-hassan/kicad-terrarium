"""A fern that moves in the wind, for the empty side of the browser."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterator
from dataclasses import astuple, dataclass, replace
from functools import lru_cache

from kicad_terrarium.core.strokes import ACROSS, DOWN, Canvas

Wind = Callable[[float], float]
Path = list[tuple[float, float, float]]
Room = tuple[int, ...]

GROWING = 2.6
_LEFT, _RIGHT, _UP = 96.0, 20.0, 106.0
_WINDS = (-0.15, 0.1, 0.35, 0.65, 0.95, 1.2)
_APART = 5.0
_TAPER = 1.6


class Breeze:
    """Air that never stands quite still, with a gust now and then.

    Calling it with a time in seconds gives the push at that time, positive to the right.
    """

    def __init__(self, seed: int | None = None) -> None:
        self._random = random.Random(seed)
        self._gusts: list[tuple[float, float, float]] = []
        self._planned = 2.0

    def gust(self, at: float, force: float, lasts: float = 1.4) -> None:
        self._gusts.append((at, force, lasts))

    def plan(self, now: float) -> None:
        """Think of the next gust and forget the ones that are over."""
        self._gusts = [gust for gust in self._gusts if now - gust[0] < 4 * gust[2]]
        if now >= self._planned:
            self.gust(now + 0.6, self._random.uniform(0.45, 0.95), self._random.uniform(1.3, 2.3))
            self._planned = now + self._random.uniform(3.4, 7.0)

    def __call__(self, time: float) -> float:
        push = 0.12 + 0.09 * math.sin(time * 0.7) + 0.035 * math.sin(time * 1.7 + 1)
        for start, force, lasts in self._gusts:
            age = (time - start) / lasts
            if 0 < age < 1:
                push += force * 0.9 * math.sin(math.pi * age) ** 2
            elif 1 <= age < 2.2:
                swing = math.sin(math.pi * (age - 1) / 1.2) * math.exp(1.5 * (1 - age))
                push -= force * 0.22 * swing
        return push


@dataclass(frozen=True)
class _Frond:
    """Lengths are dots on a canvas of the full height, angles count from straight up."""

    root: float
    lean: float
    length: float
    curl: float
    width: float
    gap: float
    tone: float
    bare: float
    delay: float
    rank: int


_LOW = _Frond(2, -0.50, 70, -1.25, 13, 5.4, 0.12, 0.26, 0.17, 0)
_TALL = _Frond(0, 0.10, 152, -2.62, 21, 5.8, 0.50, 0.13, 0.02, 10)
_MOSS = "._,-~'\"~-.,"


def _leaflet(x: float, y: float, angle: float, length: float, bend: float, tone: float) -> Path:
    count = max(2, int(length / 0.7))
    step = length / count
    points: Path = []
    for number in range(count):
        part = (number + 0.5) / count
        points.append((x, y, tone + 0.16 * part))
        x += math.sin(angle + bend * part) * step
        y -= math.cos(angle + bend * part) * step
    return points


@dataclass(frozen=True)
class Pose:
    """How a frond stands. Lengths are dots.

    The stem is ``length`` long, goes straight up for ``bend`` and then turns to the left
    around ``radius``. ``free`` mixes this with the shape that it has when nothing is in
    its way, and ``sway`` is how far it gives way to the wind.
    """

    free: float
    length: float
    bend: float
    radius: float
    sway: float

    def toward(self, other: Pose, share: float) -> Pose:
        """A pose between this one and another."""
        pairs = list(zip(astuple(self), astuple(other), strict=True))
        if share >= 1 or all(abs(new - old) <= 0.01 * abs(new) + 0.01 for old, new in pairs):
            return other
        return Pose(*(old + (new - old) * share for old, new in pairs))


@dataclass(frozen=True)
class _Joint:
    x: float
    y: float
    angle: float
    push: float
    along: float
    stem: Path


def _scale(canvas: Canvas) -> float:
    """The size at which the plant stays inside the canvas in any wind."""
    return min(canvas.height / _UP, canvas.width / (_LEFT + _RIGHT))


def root_column(columns: int, rows: int) -> int:
    """The column in which the plant is rooted. Texts beside it have to end before."""
    canvas = Canvas(columns, rows)
    return math.floor((canvas.width - _RIGHT * _scale(canvas)) / ACROSS)


def _joints(canvas: Canvas, frond: _Frond, pose: Pose, wind: Wind, time: float) -> Iterator[_Joint]:
    """The places along a stem where leaflets grow, from the root to the tip."""
    scale = _scale(canvas)
    x, y = canvas.width - (_RIGHT + frond.root) * scale, canvas.height - 1.0
    gap = frond.gap * scale
    joints, fine = int(pose.length / gap), max(6, int(gap * 1.6))
    curl = frond.curl * (1 + 1.6 * max(0.0, 1 - pose.length / (frond.length * scale)))
    arc = math.pi / 2 * abs(pose.radius)
    for joint in range(joints):
        stem: Path = []
        for step in range(fine):
            part = (joint * fine + step + 0.5) / (joints * fine)
            push = wind(time - 0.55 * part - frond.delay)
            past = part * pose.length - pose.bend
            turned = min(arc, max(0.0, past)) / -pose.radius
            turned -= 0.3 * max(0.0, past - arc) / max(1.0, pose.length - pose.bend - arc)
            angle = pose.free * (frond.lean + curl * part**1.38) + (1 - pose.free) * turned
            angle += 0.42 * push * pose.sway * part**1.4
            stem.append((x, y, frond.tone - 0.06 + 0.12 * part))
            x += math.sin(angle) * gap / fine
            y -= math.cos(angle) * gap / fine
        yield _Joint(x, y, angle, push, (part - frond.bare) / (1 - frond.bare), stem)


def _steady(push: float) -> Wind:
    return lambda _time: push


def _leaf_length(frond: _Frond, along: float, scale: float, young: float) -> float:
    """How long the leaflets are that far up the leafy part of a stem."""
    if along < 0:
        return 0.0
    shape = math.sin(math.pi * (0.16 + 0.84 * along) ** 0.8) * 0.9 + 0.1
    return shape * frond.width * scale * young * (1 - 0.25 * along)


def _leaf(joint: _Joint, frond: _Frond, hand: int, length: float, flutter: float) -> Path:
    """The leaflet on the left (-1) or the right (1) of a joint."""
    above, push = hand > 0, joint.push
    angle = joint.angle + hand * (1.08 - 0.50 * joint.along) + flutter
    tone = frond.tone + (0.16 + 0.24 * max(0, push) if above else 0.1 * max(0, push))
    bend = -0.28 * hand + 0.25 * push + (0.25 if above else 0)
    x, y = joint.x + math.sin(angle) * 1.6, joint.y - math.cos(angle) * 1.6
    return _leaflet(x, y, angle, length, bend, tone)


def _is_free(canvas: Canvas, room: Room, x: float, y: float) -> bool:
    column, row = math.floor(x / ACROSS), math.floor(y / DOWN)
    return 0 <= row < canvas.rows and room[row] <= column < canvas.columns


@lru_cache(maxsize=128)
def _reaches(
    columns: int, rows: int, room: Room, frond: _Frond, pose: Pose
) -> tuple[tuple[float, float], ...]:
    """How long the leaflets at every joint can be, so that no wind pushes one out of the room.

    The list ends where the stem itself would leave it. Neighbours differ only a little, so
    a frond gets slimmer where it is narrow instead of looking cut.
    """
    canvas = Canvas(columns, rows)
    scale = _scale(canvas)
    young = min(1.0, pose.length / (frond.length * scale)) if pose.free > 0.5 else 1.0
    found: list[list[float]] = []
    for number, push in enumerate(_WINDS):
        steady = [*_joints(canvas, frond, pose, _steady(push), 0.0)]
        for index, joint in enumerate(steady):
            if number == 0:
                found.append([_leaf_length(frond, joint.along, scale, young)] * 2)
            if not all(_is_free(canvas, room, x, y) for x, y, _tone in joint.stem):
                del found[index:]
            if index >= len(found):
                break
            for side, hand in enumerate((-1, 1)):
                length = found[index][side]
                if length < 1:
                    continue
                path = _leaf(joint, frond, hand, length, 0.0)
                inside = 0
                for x, y, _tone in path:
                    if not _is_free(canvas, room, x, y):
                        break
                    inside += 1
                found[index][side] = length * inside / len(path)
    for side in (0, 1):
        order = range(len(found))
        for way in (order, order[::-1]):
            last = math.inf
            for index in way:
                last = found[index][side] = min(found[index][side], last + _TAPER * scale)
    return tuple((left, right) for left, right in found)


def _draw_frond(
    canvas: Canvas, frond: _Frond, pose: Pose, room: Room, wind: Wind, time: float
) -> None:
    """A stem with a leaflet on both sides at every joint."""
    reaches = _reaches(canvas.columns, canvas.rows, room, frond, pose)
    stem: Path = []
    joints = _joints(canvas, frond, pose, wind, time)
    for number, (joint, lengths) in enumerate(zip(joints, reaches, strict=False)):
        stem += joint.stem
        flutter = 0.10 * joint.push * math.sin(time * 4.6 + number * 0.8 + frond.delay * 30)
        for hand, length in zip((-1, 1), lengths, strict=True):
            if length > 1.2:
                leaflet = _leaf(joint, frond, hand, length, flutter)
                inside = [point for point in leaflet if _is_free(canvas, room, *point[:2])]
                canvas.line(inside, frond.rank + (hand > 0))
    canvas.line([p for p in stem if _is_free(canvas, room, *p[:2])], frond.rank + 2)


def _poses(canvas: Canvas, room: Room) -> Iterator[tuple[Pose, float]]:
    """Ways to stand from the largest to the smallest, and how full the leaves have to be."""
    scale = _scale(canvas)
    full = _TALL.length * scale
    if not any(room):
        yield Pose(1, full, full, full, 1), 0.0
    x, ground = canvas.width - (_RIGHT + _TALL.root) * scale, canvas.height - 1.0
    top = DOWN * next((row for row, taken in enumerate(room) if taken), 0)
    beside, above = x - ACROSS * max(room), top / 2
    if beside > _APART and above > _APART:
        height = min(above, _TALL.width * scale)
        above = top - height
        radius = beside + above - _APART
        radius += math.sqrt(2 * (beside - _APART) * (above - _APART))
        radius = min(radius, 0.8 * (ground - height), 0.8 * x)
        straight = ground - height - radius
        level = x - radius - 0.06 * canvas.width
        for share in (1, 0.85, 0.7, 0.55):
            length = straight + math.pi / 2 * radius + share * level
            for sway in (1, 0.7, 0.45, 0.25):
                yield Pose(0, min(length, 1.8 * full), straight, radius, sway), 0.4
    for height in (0.9, 0.7):
        length = height * canvas.height
        for sway in (0.6, 0.3):
            yield Pose(0, length, 0.4 * length, -1.4 * length, sway), 0.35
    for size in (0.6, 0.5, 0.42, 0.35, 0.28, 0.22):
        yield Pose(1, size * full, full, full, 1), 0.6


def _stem_is_free(canvas: Canvas, room: Room, pose: Pose) -> bool:
    """Whether the stem stays in the room, which is quicker to tell than for all leaves."""
    return all(
        _is_free(canvas, room, x, y)
        for push in _WINDS
        for joint in _joints(canvas, _TALL, pose, _steady(push), 0.0)
        for x, y, _tone in joint.stem[::3]
    )


@lru_cache(maxsize=64)
def stand(columns: int, rows: int, room: Room) -> Pose:
    """The largest pose in which the tall frond stays in its room, whatever the wind does.

    ``room`` has the first free column of every row. All columns to the right are free.
    """
    canvas = Canvas(columns, rows)
    scale = _scale(canvas)
    for pose, full in _poses(canvas, room):
        if not _stem_is_free(canvas, room, pose):
            continue
        reaches = _reaches(columns, rows, room, _TALL, pose)
        joints = [*_joints(canvas, _TALL, pose, _steady(0.0), 0.0)]
        young = min(1.0, pose.length / (_TALL.length * scale)) if pose.free else 1.0
        wanted = sum(_leaf_length(_TALL, joint.along, scale, young) for joint in joints)
        if len(reaches) == len(joints) > 0 and sum(map(sum, reaches)) >= full * 2 * wanted:
            return pose
    return Pose(1, 0, 1, 1, 1)


def draw_fern(
    canvas: Canvas,
    wind: Wind,
    time: float,
    *,
    pose: Pose | None = None,
    room: Room | None = None,
    low: float = 1.0,
) -> None:
    """The plant at ``time`` seconds after it began to grow, rooted at the lower right.

    ``low`` is how far the lower frond is out, from 0 to 1. A frond that has to make room
    rolls itself up, so it always looks whole.
    """
    room = room or (0,) * canvas.rows
    pose = pose or stand(canvas.columns, canvas.rows, room)
    grown = 1 - 0.85 * max(0.0, 1 - time / GROWING) ** 3
    size = _LOW.length * _scale(canvas) * low * grown
    if low > 0.12:
        _draw_frond(canvas, _LOW, Pose(1, size, size, size, 1), room, wind, time)
    _draw_frond(canvas, _TALL, replace(pose, length=pose.length * grown), room, wind, time)
    root = root_column(canvas.columns, canvas.rows)
    for offset, char in enumerate(_MOSS):
        if room[-1] < root - 5 + offset < canvas.columns:
            canvas.text(root - 5 + offset, canvas.rows - 1, char, 0.25 + 0.05 * (offset % 4), 20)
