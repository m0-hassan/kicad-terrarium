"""What kt asks the terminal itself: how light it is, whether it shows pictures, and for keys."""

from __future__ import annotations

import os
import re
import select
import signal
import struct
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TextIO

from kicad_terrarium.core.picture import CellSize

_BACKGROUND, _KIND = "\x1b]11;?\x1b\\", "\x1b[c"
_PICTURES = "\x1b_Gi=1,s=1,v=1,a=q,t=d,f=24;AAAA\x1b\\\x1b[16t"
_FORGET_THE_LINE = "\r\x1b[K"
_COLOR = re.compile(rb"\]11;rgba?:([0-9a-fA-F]+)/([0-9a-fA-F]+)/([0-9a-fA-F]+)")
_LAST_ANSWER = re.compile(rb"\x1b\[\?[\d;]*c$")
_ANSWERS = re.compile(
    rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\?|$)|\x1b\[\?[\d;]*(?:c|$)"
    rb"|\x1b_G[^\x1b]*(?:\x1b\\?|$)|\x1b\[6;[\d;]*(?:t|$)"
)
_SHOWS_PICTURES = re.compile(rb"\x1b_Gi=1;OK\x1b")
_CELL = re.compile(rb"\x1b\[6;(\d+);(\d+)t")
_PATIENCE = 1.0
_NOT_TO_ASK = re.compile(r"(dumb|linux|unknown|[Ee]term.*|screen(\..*)?)?")
_SHARED = re.compile(r"(tmux|screen).*")
_LIGHT_COLORS = {"7", "9", "10", "11", "12", "13", "14", "15"}
_heard: dict[str, bytes | None] = {}


def open_streams() -> None:
    """Open the input and the outputs that kt was started without, so that they lead nowhere."""
    for name, mode in (("stdin", "r"), ("stdout", "w"), ("stderr", "w")):
        if getattr(sys, name) is None:
            setattr(sys, name, Path(os.devnull).open(mode, encoding="utf-8"))


@contextmanager
def ending_in_order() -> Iterator[None]:
    """Clean up the terminal also when another program ends kt, which is then no accident.

    Nothing can interrupt that, however often the other program asks.
    """

    def end(number: int, _frame: object) -> None:
        signal.signal(number, signal.SIG_IGN)
        sys.exit(128 + number)

    before = signal.signal(signal.SIGTERM, end)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, before)


def _open_terminal(stream: TextIO | None) -> int | None:
    """The terminal behind a stream, or None if it isn't kt's to use now.

    A job in the background would be stopped, and two kt at once would read each other's answers.
    So the terminal is locked until it is closed. Opened anew, it never makes kt wait for a key.
    Its own name matters, because all windows share the file ``/dev/tty`` and its lock.
    """
    try:
        import fcntl

        if stream is None or os.tcgetpgrp(stream.fileno()) != os.getpgrp():
            return None
        terminal = os.open(os.ttyname(stream.fileno()), os.O_RDWR | os.O_NONBLOCK)
    except (ImportError, OSError, ValueError):
        return None
    try:
        fcntl.flock(terminal, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(terminal)
        return None
    return terminal


@contextmanager
def _single_keys(stream: TextIO | None) -> Iterator[int | None]:
    """Let kt see each key at once, without showing it. Gives None where it may not do that.

    A terminal that doesn't wait for whole lines is in the hands of another program.
    """
    terminal = _open_terminal(stream)
    if terminal is None:
        yield None
        return
    import termios
    import tty

    before = termios.tcgetattr(terminal)
    free = bool(before[3] & termios.ICANON)
    try:
        if free:
            tty.setcbreak(terminal, termios.TCSANOW)
        yield terminal if free else None
    finally:
        if free:
            termios.tcsetattr(terminal, termios.TCSANOW, before)
        os.close(terminal)


def _has_input(terminal: int, seconds: float) -> bool:
    return bool(select.select([terminal], [], [], max(0.0, seconds))[0])


@contextmanager
def watch_keys() -> Iterator[Callable[[float], bool]]:
    """Wait for a key without taking it, so that what somebody types meanwhile reaches the shell."""
    with _single_keys(sys.stdin) as terminal:
        yield lambda seconds: terminal is None or _has_input(terminal, seconds)


def _ask(terminal: int, question: str) -> bytes:
    """What the terminal says about itself, read up to the end of its last answer.

    Terminals answer in order, and nearly all of them say what kind they are. So nobody has to
    wait for one that doesn't know the question before that. Keys that somebody types meanwhile go
    back to the shell, unless the system forbids that.
    """
    import fcntl
    import termios

    print(question + _KIND, end="", flush=True)
    answer, until = b"", time.monotonic() + _PATIENCE
    with suppress(OSError):
        while _has_input(terminal, until - time.monotonic()) and (piece := os.read(terminal, 1)):
            answer += piece
            if _LAST_ANSWER.search(answer):
                break
    with suppress(OSError):
        for key in _ANSWERS.sub(b"", answer):
            fcntl.ioctl(terminal, termios.TIOCSTI, bytes([key]))
    return answer


def _answer(question: str) -> bytes | None:
    """What the terminal answers, or None if it isn't asked. kt asks each question only once.

    Keys that somebody has typed already belong to the shell, so then kt doesn't ask. It doesn't
    ask GNU Screen either, because that answers in the wrong order and the shell gets the rest.
    One that has said nothing at all is left in peace, so nobody waits for it twice.
    """
    if question not in _heard:
        _heard[question] = None
        silent = b"" in _heard.values() or "STY" in os.environ
        if not silent and not _NOT_TO_ASK.fullmatch(os.environ.get("TERM", "")):
            with _single_keys(sys.stdout) as terminal:
                if terminal is not None and not _has_input(terminal, 0):
                    _heard[question] = _ask(terminal, question)
    return _heard[question]


def has_light_background() -> bool:
    """Whether the terminal is a light one. If it doesn't say so, kt takes it for a dark one."""
    color = _COLOR.search(_answer(_BACKGROUND) or b"")
    if color is None:
        return os.environ.get("COLORFGBG", "").rpartition(";")[2] in _LIGHT_COLORS
    red, green, blue = (int(part, 16) / int(b"f" * len(part), 16) for part in color.groups())
    return 0.299 * red + 0.587 * green + 0.114 * blue > 0.5


def _window() -> tuple[int, int, int, int]:
    """Rows, columns, and the width and height in pixels, or zeros for what isn't known."""
    try:
        import fcntl
        import termios

        found = fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, bytes(8))
    except (ImportError, OSError, ValueError):
        return 0, 0, 0, 0
    rows, columns, width, height = struct.unpack("HHHH", found)
    return rows, columns, width, height


def cell_size(before: CellSize | None = None) -> CellSize | None:
    """How large a character is now, or None if the terminal doesn't say so.

    The window can be a little larger than its characters. So a size that was right ``before``
    stays as long as it still explains the window. It changes with the size of the font.
    """
    rows, columns, width, height = _window()
    if not (rows and columns and width >= columns and height >= rows):
        return before
    if before is not None:
        wide, high = width / before.width, height / before.height
        if columns <= wide < columns + 2 and rows <= high < rows + 2:
            return before
    return CellSize(width // columns, height // rows)


def ask_for_pictures() -> CellSize | None:
    """How large a character is, if the terminal can show pictures behind its text, or None.

    kt asks with the smallest picture there is. A terminal that doesn't know the question can
    print it, so the line is emptied again. tmux would take it for the title of its window.
    """
    if "TMUX" in os.environ or _SHARED.fullmatch(os.environ.get("TERM", "")):
        return None
    answer = _answer(_PICTURES + _FORGET_THE_LINE) or b""
    if not _SHOWS_PICTURES.search(answer):
        return None
    size = _CELL.search(answer)
    high, wide = (int(size[1]), int(size[2])) if size else (0, 0)
    return CellSize(wide, high) if high and wide else cell_size()
