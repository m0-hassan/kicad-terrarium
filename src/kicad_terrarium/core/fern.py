"""A fern that moves in the wind, for the empty side of the browser."""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from dataclasses import dataclass

from kicad_terrarium.core.strokes import Canvas

Wind = Callable[[float], float]
Path = list[tuple[float, float, float]]

GROWING = 2.6
_FULL_HEIGHT = 96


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


_LOW = _Frond(16, -0.50, 70, -1.25, 13, 5.4, 0.12, 0.26, 0.17, 0)
_TALL = _Frond(14, 0.10, 152, -2.62, 21, 5.8, 0.50, 0.13, 0.02, 10)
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


def _draw_frond(canvas: Canvas, frond: _Frond, wind: Wind, time: float, grown: float) -> None:
    """A stem that bends over, with a leaflet on both sides at every joint.

    A young frond is short and rolled up, so growing means getting longer and unrolling.
    """
    scale = canvas.height / _FULL_HEIGHT
    x, y = canvas.width - frond.root * scale, canvas.height - 1.0
    curl = frond.curl * (1 + 1.6 * (1 - grown))
    gap = frond.gap * scale
    joints = max(1, int(frond.length * scale * grown / gap))
    fine = max(6, int(gap * 1.6))
    stem: Path = []
    for joint in range(joints):
        for step in range(fine):
            part = (joint * fine + step + 0.5) / (joints * fine)
            push = wind(time - 0.55 * part - frond.delay)
            angle = frond.lean + curl * part**1.38 + 0.42 * push * part**1.4
            stem.append((x, y, frond.tone - 0.06 + 0.12 * part))
            x += math.sin(angle) * gap / fine
            y -= math.cos(angle) * gap / fine
        if part < frond.bare:
            continue
        along = (part - frond.bare) / (1 - frond.bare)
        reach = math.sin(math.pi * (0.16 + 0.84 * along) ** 0.8) * 0.9 + 0.1
        reach *= frond.width * scale * grown * (1 - 0.25 * along)
        flutter = 0.10 * push * math.sin(time * 4.6 + joint * 0.8 + frond.delay * 30)
        for hand in (-1, 1):
            above = hand > 0
            turned = angle + hand * (1.08 - 0.50 * along) + flutter
            tone = frond.tone + (0.16 + 0.24 * max(0, push) if above else 0.1 * max(0, push))
            bend = -0.28 * hand + 0.25 * push + (0.25 if above else 0)
            root = x + math.sin(turned) * 1.6, y - math.cos(turned) * 1.6
            canvas.line(_leaflet(*root, turned, reach, bend, tone), frond.rank + above)
    canvas.line(stem, frond.rank + 2)


def draw_fern(canvas: Canvas, wind: Wind, time: float, low: float = 1.0) -> None:
    """The plant at ``time`` seconds after it began to grow, rooted at the lower right.

    ``low`` is how much of the lower frond is out, from 0 to 1. The tall one makes an arch.
    """
    grown = 1 - 0.85 * max(0.0, 1 - time / GROWING) ** 3
    if low > 0.12:
        _draw_frond(canvas, _LOW, wind, time, grown * low)
    _draw_frond(canvas, _TALL, wind, time, grown)
    root = canvas.columns - round(7 * canvas.height / _FULL_HEIGHT)
    for offset, char in enumerate(_MOSS):
        canvas.text(root - 6 + offset, canvas.rows - 1, char, 0.25 + 0.05 * (offset % 4), 20)
