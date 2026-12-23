"""Pictures that move for a moment, for the welcome and for a sealed project."""

from __future__ import annotations

import os
import select
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

from rich.console import Console
from rich.live import Live
from rich.text import Text

from kicad_terrarium.core.config import Theme
from kicad_terrarium.core.fern import GROWING, Breeze, draw_fern, stand
from kicad_terrarium.core.page import SHADES
from kicad_terrarium.core.strokes import Canvas
from kicad_terrarium.presentation import GREENS

GROWN = 60.0
_FRAMES, _CLEAR, _LEAST_ROWS = 20, 3, 12
_LEAST_HEIGHT = 2.5


@contextmanager
def _keys() -> Iterator[Callable[[float], bool]]:
    """Wait for a key without taking it, so that what somebody types meanwhile reaches the shell."""
    try:
        import termios
    except ImportError:
        yield lambda _seconds: True
        return
    try:
        source = sys.stdin.fileno()
        before = termios.tcgetattr(source)
        ours = os.tcgetpgrp(source) == os.getpgrp()
    except (OSError, ValueError, termios.error):
        ours = False
    if not ours:
        yield lambda _seconds: True
        return
    quiet = [*before]
    quiet[3] &= ~(termios.ICANON | termios.ECHO)
    termios.tcsetattr(source, termios.TCSANOW, quiet)
    try:
        yield lambda seconds: bool(select.select([source], [], [], max(0.0, seconds))[0])
    finally:
        termios.tcsetattr(source, termios.TCSANOW, before)


def can_move(console: Console) -> bool:
    return console.is_terminal and not console.is_dumb_terminal


def play(console: Console, picture: Callable[[float], Text], seconds: float) -> None:
    """Show how a picture comes to be, and leave it there. Any key ends the movement at once."""
    with _keys() as pressed, Live(console=console, auto_refresh=False) as live:
        began = time.monotonic()
        for frame in range(1, int(seconds * _FRAMES) + 1):
            live.update(picture(time.monotonic() - began), refresh=True)
            if pressed(began + frame / _FRAMES - time.monotonic()):
                break
        live.update(picture(GROWN), refresh=True)


def with_fern(
    lines: Sequence[Text], columns: int, theme: Theme, pace: float
) -> Callable[[float], Text] | None:
    """The lines with a fern that grows to their right, or None if there is no room for one.

    A stem of less than ``_LEAST_HEIGHT`` dots for each line, out of four, looks trampled.
    """
    rows = max(_LEAST_ROWS, len(lines) + 1)
    page = [*lines, *(Text() for _ in range(rows - len(lines)))]
    room = tuple(line.cell_len + _CLEAR if line else 0 for line in page)
    pose = stand(columns, rows, room)
    if pose.length < _LEAST_HEIGHT * rows:
        return None
    greens = [f"color({number})" for number in GREENS[theme]]
    breeze = Breeze(2)
    breeze.gust(1.1, 0.7, 1.2)

    def picture(age: float) -> Text:
        canvas = Canvas(columns, rows)
        draw_fern(canvas, breeze, age * pace * GROWING, pose=pose, room=room, low=0.0)
        shown = []
        for row, words in enumerate(page):
            line = words.copy()
            leaves = {column: cell for (column, down), cell in canvas.cells.items() if down == row}
            for column in sorted(leaves):
                line.append(" " * (column - line.cell_len))
                shade = min(SHADES - 1, max(0, int(leaves[column].tone * SHADES)))
                line.append(leaves[column].char, greens[shade])
            shown.append(line)
        return Text("\n", no_wrap=True).join(shown)

    return picture
