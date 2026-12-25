"""Show the lines of a drawing as a picture, in a terminal with the graphics protocol of Kitty.

The words stay the terminal's own text and lie in front of the picture. Ghostty, Kitty, WezTerm
and others know this protocol: https://sw.kovidgoyal.net/kitty/graphics-protocol/
"""

from __future__ import annotations

import signal
import sys
from base64 import standard_b64encode
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import lru_cache

from kicad_terrarium.core.config import Theme
from kicad_terrarium.core.page import Backdrop
from kicad_terrarium.core.picture import CellSize, Color, Inks, Picture, paint
from kicad_terrarium.presentation import GOLD, GREENS
from kicad_terrarium.terminal import cell_size

_ID = 27508
_PIECE = 4096
_LINES = {Theme.DARK: 249, Theme.LIGHT: 240}
_OPACITY = {Theme.DARK: 24, Theme.LIGHT: 22}
_TOGETHER, _DONE = b"\x1b[?2026h", b"\x1b[?2026l"
_REMOVE = f"\x1b_Ga=d,d=I,i={_ID},q=2\x1b\\".encode()
_UNKNOWN = object()


def _rgb(number: int) -> Color:
    """One of the 240 colors that every terminal with 256 of them has in the same place."""
    if number >= 232:
        grey = 10 * number - 2312
        return grey, grey, grey
    red, green, blue = (
        0 if part == 0 else 55 + 40 * part
        for part in ((number - 16) // 36, (number - 16) // 6 % 6, (number - 16) % 6)
    )
    return red, green, blue


def _inks(theme: Theme) -> Inks:
    """The lines of the body in grey, the pins in gold, and a touch of green inside."""
    lines = _rgb(_LINES[theme]), _rgb(GOLD[theme])
    return Inks(lines, _rgb(GREENS[theme][4]), _OPACITY[theme])


_painted = lru_cache(maxsize=32)(paint)


def _place(picture: Picture, backdrop: Backdrop) -> bytes:
    """What puts a picture behind the text and leaves the cursor where it was.

    A picture with the same number as the one before replaces it.
    """
    column, row = backdrop.column + picture.column, backdrop.row + picture.row
    data = standard_b64encode(picture.png)
    pieces = [data[start : start + _PIECE] for start in range(0, len(data), _PIECE)]
    settings = f"a=T,f=100,i={_ID},p=1,c={picture.columns},r={picture.rows},z=-1,C=1,q=2,"
    parts = [f"\x1b7\x1b[{row + 1};{column + 1}H".encode()]
    for number, piece in enumerate(pieces, 1):
        more = f"m={int(number < len(pieces))};"
        parts.append(b"\x1b_G" + (settings + more).encode() + piece + b"\x1b\\")
        settings = ""
    return b"".join(parts) + b"\x1b8"


def _send(data: bytes) -> None:
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


@contextmanager
def _undisturbed() -> Iterator[None]:
    """Let Ctrl-C and Ctrl-Z wait, so that a terminal never gets only a part of a picture."""
    before = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTSTP})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)


class Pictures:
    """The one picture that is in the terminal now. Without the size of a cell there is none."""

    def __init__(self, cell: CellSize | None, theme: Theme) -> None:
        self._cell = cell
        self._inks = _inks(theme)
        self._shown: object = None

    def __enter__(self) -> Pictures:
        """Keep Ctrl-C from cutting a picture off, and notice when somebody is back after Ctrl-Z."""
        if self._cell is not None:
            import curses

            curses.noqiflush()
            signal.siginterrupt(signal.SIGTSTP, True)
            signal.signal(signal.SIGCONT, lambda *_: self.forget())
        return self

    def __exit__(self, *_: object) -> None:
        """Take the picture out of the terminal and its memory, whatever has happened."""
        if self._cell is not None:
            signal.signal(signal.SIGCONT, signal.SIG_DFL)
            _send(_REMOVE + _DONE)

    def show(self, backdrop: Backdrop | None, refresh: Callable[[], None]) -> None:
        """Bring the picture up to date, in one step with the text that ``refresh`` writes.

        Nothing is sent while the drawing, its place and the size of the font stay the same.
        """
        if self._cell is None:
            return
        self._cell = cell_size(self._cell) or self._cell
        wanted = (backdrop, self._cell) if backdrop is not None else None
        if wanted == self._shown:
            return
        change = _REMOVE
        if backdrop is not None:
            change = _place(_painted(backdrop.canvas, self._cell, self._inks), backdrop)
        with _undisturbed():
            _send(_TOGETHER)
            refresh()
            _send(change + _DONE)
            self._shown = wanted

    def forget(self) -> None:
        """The terminal has emptied its screen, so the picture has to be sent or removed again."""
        self._shown = _UNKNOWN
