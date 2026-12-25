"""What kt asks the terminal itself: how light its background is, and whether a key was pressed."""

from __future__ import annotations

import os
import re
import select
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from functools import cache
from typing import TextIO

_BACKGROUND, _KIND = "\x1b]11;?\x1b\\", "\x1b[c"
_COLOR = re.compile(rb"\]11;rgba?:([0-9a-fA-F]+)/([0-9a-fA-F]+)/([0-9a-fA-F]+)")
_LAST_ANSWER = re.compile(rb"\x1b\[\?[\d;]*c$")
_PATIENCE = 1.0
_NOT_TO_ASK = re.compile(r"(dumb|linux|unknown|[Ee]term.*|screen(\..*)?)?")
_LIGHT_COLORS = {"7", "9", "10", "11", "12", "13", "14", "15"}


def _open_terminal(stream: TextIO) -> int | None:
    """The terminal behind a stream, or None if it isn't kt's to use now.

    A job in the background would be stopped, and a terminal that doesn't wait for whole lines
    is in another program's hands. Opened anew, it never makes kt wait for a key.
    """
    try:
        import termios

        if os.tcgetpgrp(stream.fileno()) != os.getpgrp():
            return None
        terminal = os.open("/dev/tty", os.O_RDWR | os.O_NONBLOCK)
    except (ImportError, OSError, ValueError):
        return None
    if termios.tcgetattr(terminal)[3] & termios.ICANON:
        return terminal
    os.close(terminal)
    return None


@contextmanager
def _single_keys(stream: TextIO) -> Iterator[int | None]:
    """Let kt see each key at once, without showing it. Gives None where it may not do that."""
    terminal = _open_terminal(stream)
    if terminal is None:
        yield None
        return
    import termios
    import tty

    before = termios.tcgetattr(terminal)
    tty.setcbreak(terminal, termios.TCSANOW)
    try:
        yield terminal
    finally:
        termios.tcsetattr(terminal, termios.TCSANOW, before)
        os.close(terminal)


def _has_input(terminal: int, seconds: float) -> bool:
    return bool(select.select([terminal], [], [], max(0.0, seconds))[0])


@contextmanager
def watch_keys() -> Iterator[Callable[[float], bool]]:
    """Wait for a key without taking it, so that what somebody types meanwhile reaches the shell."""
    with _single_keys(sys.stdin) as terminal:
        yield lambda seconds: terminal is None or _has_input(terminal, seconds)


def _ask_for_background(terminal: int) -> bytes:
    """What the terminal says about itself, read up to the end of its last answer.

    Terminals answer in order, and nearly all of them say what kind they are. So nobody has to
    wait for one that doesn't know the question about the background.
    """
    print(_BACKGROUND + _KIND, end="", flush=True)
    answer, until = b"", time.monotonic() + _PATIENCE
    with suppress(OSError):
        while _has_input(terminal, until - time.monotonic()) and (piece := os.read(terminal, 1)):
            answer += piece
            if _LAST_ANSWER.search(answer):
                break
    return answer


@cache
def has_light_background() -> bool:
    """Whether the terminal is a light one. If it doesn't say so, kt takes it for a dark one.

    Keys that somebody has typed already belong to the shell, so then kt doesn't ask. It doesn't
    ask GNU Screen either, because that answers in the wrong order and the shell gets the rest.
    """
    color = None
    if "STY" not in os.environ and not _NOT_TO_ASK.fullmatch(os.environ.get("TERM", "")):
        with _single_keys(sys.stdout) as terminal:
            if terminal is not None and not _has_input(terminal, 0):
                color = _COLOR.search(_ask_for_background(terminal))
    if color is None:
        return os.environ.get("COLORFGBG", "").rpartition(";")[2] in _LIGHT_COLORS
    red, green, blue = (int(part, 16) / int(b"f" * len(part), 16) for part in color.groups())
    return 0.299 * red + 0.587 * green + 0.114 * blue > 0.5
