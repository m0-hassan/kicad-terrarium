"""What the browser looks like, and the terminal that shows it."""

from __future__ import annotations

import math
import os
import textwrap
import time
from contextlib import suppress
from dataclasses import dataclass, field
from functools import lru_cache
from string import ascii_letters
from typing import Any

from kicad_terrarium.commands.pictures import Pictures
from kicad_terrarium.core import sketch_pieces as tones
from kicad_terrarium.core.browse import Action, Browser, Screen
from kicad_terrarium.core.companions import Preview, Previews, State
from kicad_terrarium.core.config import Theme
from kicad_terrarium.core.fern import Breeze, Pose, Room, draw_fern, root_column, stand
from kicad_terrarium.core.library import SymbolSource, source_definitions
from kicad_terrarium.core.page import (
    MARK,
    PIN,
    PLAIN,
    QUIET,
    SHADES,
    STRONG,
    Backdrop,
    Page,
    leaf,
)
from kicad_terrarium.core.pen import SIMPLE
from kicad_terrarium.core.sketch import Sketch, draw_sketch, read_sketch
from kicad_terrarium.core.strokes import Canvas
from kicad_terrarium.presentation import GOLD, GREENS, GREY, counted
from kicad_terrarium.terminal import ask_for_pictures, cell_size, ending_in_order

SMALLEST = (38, 8)
TWO_SIDES = 64
_STAGE_COLUMNS, _STAGE_ROWS = 31, 13
_CAPTION = 5
_UNCUT = 200
_PAUSE_AFTER, _SETTLED_AFTER = 90.0, 1.0
_FRAME = 100
_AT_ONCE = 10
_ENDS_OF_ANSWERS = {
    "_": frozenset("\\"),
    "]": frozenset("\\\x07"),
    "[": frozenset(ascii_letters + "~"),
}
_WINDOWS = os.name == "nt"
_STYLES = {tones.LINE: PLAIN, tones.PIN: PIN, tones.NUMBER: QUIET, tones.NAME: PLAIN}
_MODELS = {
    State.COPIED: "3D model included",
    State.KICADS: "3D model from KiCad",
    State.MISSING: "3D model isn't here",
    State.NONE: "no 3D model",
}


class TerminalError(RuntimeError):
    """The terminal can't show a full-screen view."""


@dataclass
class View:
    """What a page shows besides the list. With ``pictures`` the lines of a part are left out.

    ``tall`` is how high a character of this terminal is, compared with twice its width.
    """

    target: str
    fern: bool = True
    pictures: bool = False
    tall: float = 1.0
    typing: bool = False
    breeze: Breeze = field(default_factory=Breeze)
    time: float = 0.0
    low: float = 1.0
    pose: Pose | None = None

    def pass_time(self, now: float, browser: Browser, columns: int, rows: int) -> None:
        """The fern makes room for the picture of a part and comes back after it."""
        passed, self.time = now - self.time, now
        self.breeze.plan(now)
        side = _side(columns, rows)
        if side is None:
            return
        shown = _shown(browser, side, self)
        self.low = min(1.0, max(0.0, self.low + (-2 if shown else 2) * passed))
        target = stand(side.columns, side.rows, shown.room if shown else (0,) * side.rows)
        share = 1 - math.exp(-passed / 0.15)
        self.pose = self.pose.toward(target, share) if self.pose else target


_definitions = lru_cache(maxsize=4)(source_definitions)
_previews = lru_cache(maxsize=4)(Previews)
_words_of = lru_cache(maxsize=8)(tones.words_of)


@lru_cache(maxsize=64)
def _sketch(part: SymbolSource) -> Sketch | None:
    """What the part looks like. A part that can't be drawn just has no picture."""
    try:
        return read_sketch(part.symbol, _definitions(part.library))
    except (OSError, ValueError, KeyError, ArithmeticError):
        return None


@lru_cache(maxsize=8)
def _picture(part: SymbolSource, columns: int, rows: int, tall: float) -> Canvas | None:
    sketch = _sketch(part)
    with suppress(ValueError, ArithmeticError):
        return None if sketch is None else draw_sketch(sketch, columns, rows, tall)
    return None


def _draw_header(page: Page, target: str) -> None:
    """The name of kt in the greens of the fern, and where a part is copied to if there is room."""
    name, into = "kicad-terrarium", "into "
    for offset, char in enumerate(name):
        page.put(2 + offset, 0, char, leaf(0.45 + 0.5 * offset / len(name)))
    start = page.columns - len(into) - len(target) - 2
    if target and start > len(name) + 6:
        page.put(page.put(start, 0, into, QUIET), 0, target)


def _draw_place(page: Page, browser: Browser, view: View, end: int) -> None:
    """The way to this list, or what is being searched for."""
    if browser.screen.query is not None:
        column = page.put(2, 2, "/ ", QUIET)
        column = page.put(column, 2, browser.screen.query, STRONG, end - 8)
        if view.typing:
            page.put(column, 2, "_", MARK)
    else:
        trail = shown = browser.trail
        for left_out in range(1, len(trail)):
            if len(" / ".join(shown)) <= end - 2:
                break
            shown = ["..", *trail[left_out:]]
        column = 2
        for number, title in enumerate(shown):
            column = page.put(column, 2, " / " if number else "", QUIET, end)
            column = page.put(column, 2, title, QUIET if title == ".." else PLAIN, end)


def _draw_list(page: Page, screen: Screen, end: int, bottom: int) -> None:
    """The rows around the selected one."""
    first = 4 if screen.title else 2
    height = max(1, bottom - first)
    start = max(0, min(screen.cursor - height // 2, len(screen.items) - height))
    if not screen.items:
        nothing = "Nothing found." if screen.query else "Type part of a name."
        page.put(4, first, nothing, QUIET, end)
    for row, item in enumerate(screen.items[start : start + height], first):
        chosen = start + row - first == screen.cursor
        if chosen:
            page.put(2, row, ">", MARK)
        column = page.put(4, row, item.label, STRONG if chosen else PLAIN, end)
        room = end - column - 2
        if item.note and (room >= len(item.note) or room > 9):
            page.put(column + 2, row, item.note, QUIET, end)


def _keys(browser: Browser, view: View) -> list[tuple[str, str]]:
    """What can be done now, as keys and words."""
    if view.typing:
        return [("enter", "to the list"), ("esc", "cancel")]
    keys, item = [], browser.selected
    if item is not None and (item.children is not None or item.action is not None):
        whole = item.part is not None and item.label == item.part.symbol
        copy = f"copy to {view.target}" if whole else "copy"
        keys.append(("enter", "open" if item.children is not None else copy))
    keys.append(("/", "search"))
    return [*keys, ("esc", "back")] if browser.trail else [*keys, ("q", "quit")]


def _draw_keys(page: Page, browser: Browser, view: View) -> None:
    column = 2
    for key, words in _keys(browser, view):
        column = page.put(column, page.rows - 1, key) + 1
        column = page.put(column, page.rows - 1, words, QUIET) + 3


@dataclass(frozen=True)
class _Side:
    """The part of the page beside the list."""

    left: int
    top: int
    columns: int
    rows: int


def _side(columns: int, rows: int) -> _Side | None:
    """The space beside the list, if the terminal is large enough for two sides."""
    if columns < TWO_SIDES or rows < 16:
        return None
    left = max(32, columns * 2 // 5) + 2
    return _Side(left, 1, columns - left - 1, rows - 3)


@dataclass(frozen=True)
class _Shown:
    """The picture of a part, the words under it, and the room that both leave for the fern."""

    picture: Canvas | None
    column: int
    row: int
    caption: int
    lines: list[tuple[str, int]]
    room: Room


def _preview(part: SymbolSource, sketch: Sketch) -> Preview | None:
    """What the part brings along. If kt can't find that out, copying it says why."""
    try:
        return _previews(part.library).look(part.symbol, sketch.footprint)
    except (OSError, ValueError):
        return None


def _companions(preview: Preview | None, wide: int) -> list[str]:
    """What the footprint is like and whether there is a 3D model, in one line if it fits."""
    if preview is None or preview.footprint is State.NONE:
        return []
    if preview.footprint is State.MISSING:
        return ["footprint isn't here"]
    model = _MODELS[preview.model]
    if preview.footprint is State.KICADS:
        model = f"{model} in KiCad" if preview.model is State.NONE else "comes with KiCad"
    pads = [counted(preview.pads, "pad")] if preview.pads is not None else []
    return textwrap.wrap(", ".join([*pads, model]), wide)


def _words(part: SymbolSource, sketch: Sketch, wide: int, high: int) -> list[tuple[str, int]]:
    """Name, pins, footprint, what comes along, and as much of the description as fits."""
    facts = counted(sketch.pin_count, "pin")
    if sketch.units > 1:
        facts += "  " + counted(sketch.units, "unit")
    preview = _preview(part, sketch)
    named = preview.name if preview is not None else sketch.footprint.rpartition(":")[2]
    footprint = named or "no footprint"
    ends = [f"{facts}  {footprint}"]
    if len(ends[0]) > wide:
        ends = [facts, footprint]
    ends += _companions(preview, wide)
    about = textwrap.wrap(sketch.description, wide)
    most = max(0, high - 1 - len(ends))
    if len(about) > most > 0:
        about = [*about[: most - 1], about[most - 1][: wide - 3].rstrip(" ,;") + " .."]
    lines = [(part.symbol, STRONG), *((line, PLAIN) for line in ends)]
    return [*lines, *((line, QUIET) for line in about[:most])][:high]


def _stage(side: _Side) -> tuple[int, int]:
    """The first row of the stage for a picture, and the blank row between it and the caption.

    The stage leaves the rows above it to the fern if there are enough of them.
    """
    floor = side.rows - _CAPTION - 1
    top = floor - max(_STAGE_ROWS, floor // 2)
    return (top if top > 4 else 1), floor


@lru_cache(maxsize=32)
def _arrange(part: SymbolSource, side: _Side, fern: bool, tall: float) -> _Shown | None:
    """Give every part the same place, so that neither the words nor the fern jump about.

    The picture stands in the middle of a stage, with the caption under it and the root of
    the fern to the right of both. Only a part that is larger than the stage gets more room,
    first above it and then two rows of the caption.
    """
    sketch = _sketch(part)
    if sketch is None:
        return None
    top, floor = _stage(side)
    picture = _picture(part, side.columns - 1, _UNCUT, tall)
    if picture is None or picture.rows > floor - 1:
        picture = _picture(part, side.columns - 1, floor + 1, tall)
        floor += 2 if picture is not None else 0
    root = root_column(side.columns, side.rows) if fern else side.columns + 5
    caption = side.rows - floor - 1
    lines = _words(part, sketch, root - 7, caption)
    room = [0] * (floor + 1) + [root - 6] * caption
    if picture is None or not picture.cells:
        return _Shown(None, 0, 0, floor + 1, lines, tuple(room))
    top = min(top, max(1, floor - picture.rows))
    drawn = [column for column, _row in picture.cells]
    width, wide = max(drawn) - min(drawn) + 1, root - 5
    left = max(0, (wide - width) // 2)
    right = left + width
    if width <= wide:
        right = max(right, (wide + _STAGE_COLUMNS) // 2)
    room[top - 1 : floor + 1] = [right + 2] * (floor + 2 - top)
    row = top + (floor - top - picture.rows) // 2
    return _Shown(picture, left - min(drawn), row, floor + 1, lines, tuple(room))


def _shown(browser: Browser, side: _Side, view: View) -> _Shown | None:
    """What there is to see of the selected part."""
    item = browser.selected
    if item is None or item.part is None:
        return None
    return _arrange(item.part, side, view.fern, view.tall)


def _draw_side(page: Page, browser: Browser, view: View, side: _Side) -> None:
    """The fern, and in front of it the selected part."""
    shown = _shown(browser, side, view)
    if view.fern:
        canvas = Canvas(side.columns, side.rows)
        room = shown.room if shown else None
        draw_fern(canvas, view.breeze, view.time, pose=view.pose, room=room, low=view.low)
        page.lay(canvas, side.left, side.top, leaf)
    if shown is None:
        return
    if shown.picture is not None:
        drawing, place = shown.picture, (side.left + shown.column, side.top + shown.row)
        if view.pictures and drawing.strokes:
            page.backdrop = Backdrop(drawing, *place)
            drawing = _words_of(drawing)
        page.lay(drawing, *place, lambda tone: _STYLES[int(tone)])
    end = side.left + (shown.room[-1] - 1 if view.fern else side.columns)
    for row, (line, style) in enumerate(shown.lines, side.top + shown.caption):
        page.put(side.left, row, line, style, end)


def compose(browser: Browser, view: View, columns: int, rows: int) -> Page:
    """The whole screen for this moment."""
    page = Page(columns, rows)
    if columns < SMALLEST[0] or rows < SMALLEST[1]:
        page.put(0, 0, "Make this window larger. q quits.")
        return page
    side = _side(columns, rows)
    end = side.left - 2 if side else columns - 2
    if side:
        _draw_side(page, browser, view, side)
    _draw_header(page, view.target)
    _draw_place(page, browser, view, end)
    _draw_list(page, browser.screen, end, rows - 2)
    _draw_keys(page, browser, view)
    return page


def _styles(curses: Any, theme: Theme, colors: bool) -> list[int]:
    """A terminal attribute for every style. The background stays the terminal's own."""
    plain = [curses.A_NORMAL, curses.A_BOLD, curses.A_DIM, curses.A_BOLD, curses.A_NORMAL]
    greens = [curses.A_DIM] * (SHADES // 2) + [curses.A_NORMAL] * (SHADES - SHADES // 2)
    if curses.has_colors():
        curses.use_default_colors()
    if not colors or not curses.has_colors():
        return plain + greens
    if curses.COLORS < 256 or curses.COLOR_PAIRS < SHADES + 4:
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        green = curses.color_pair(1)
        return [*plain[:3], green | curses.A_BOLD, plain[4], *(green | style for style in greens)]
    for number, color in enumerate((*GREENS[theme], GOLD[theme], GREY.get(theme, -1)), 1):
        curses.init_pair(number, color, -1)
    *leaves, gold, grey = (curses.color_pair(number + 1) for number in range(SHADES + 2))
    quiet = grey if theme in GREY else curses.A_DIM
    return [*plain[:2], quiet, leaves[4] | curses.A_BOLD, gold, *leaves]


def _type(browser: Browser, view: View, key: int | str) -> None:
    """A key while the query is being typed."""
    query = browser.screen.query or ""
    if key in ("\n", "\r"):
        view.typing = False
    elif key == "\x1b":
        view.typing = False
        browser.back()
    elif key in ("\x7f", "\b"):
        browser.search(query[:-1])
    elif isinstance(key, str) and key.isprintable():
        browser.search(query + key)


def _press(browser: Browser, view: View, key: int | str, curses: Any) -> tuple[bool, Action | None]:
    """Whether the browser is done after this key, and what was picked."""
    key = {curses.KEY_ENTER: "\n", curses.KEY_BACKSPACE: "\x7f"}.get(key, key)
    if key == curses.KEY_UP or key == "k" and not view.typing:
        browser.move(-1)
    elif key == curses.KEY_DOWN or key == "j" and not view.typing:
        browser.move(1)
    elif view.typing:
        _type(browser, view, key)
    elif key == "q":
        return True, None
    elif key == "/":
        view.typing = True
        browser.search("")
    elif key == "\x1b":
        return not browser.back(), None
    elif key in (curses.KEY_LEFT, "\x7f", "\b", "h"):
        browser.back()
    elif key in (curses.KEY_RIGHT, "l"):
        browser.open()
    elif key in ("\n", "\r"):
        action = browser.enter()
        return action is not None, action
    return False, None


def _next_key(window: Any) -> int | str | None:
    """The next key, or None if there was none in time. Some builds of curses know only bytes."""
    import curses

    if not hasattr(window, "get_wch"):
        key: int = window.getch()
        return None if key < 0 else chr(key) if key < 256 else key
    try:
        typed: int | str = window.get_wch()
    except curses.error:
        return None
    return typed


def _read_key(window: Any) -> int | str | None:
    """What somebody has pressed, or None for nothing and for a late answer of the terminal.

    kt has asked the terminal about itself before, and doesn't wait for long. An answer begins
    like the key Esc, but goes on at once.
    """
    import curses

    key = _next_key(window)
    if key != "\x1b":
        return key
    window.timeout(_AT_ONCE)
    kind = _next_key(window)
    if kind not in _ENDS_OF_ANSWERS:
        if kind is not None:
            curses.unget_wch(kind) if isinstance(kind, str) else curses.ungetch(kind)
        return key
    while (part := _next_key(window)) is not None and part not in _ENDS_OF_ANSWERS[kind]:
        pass
    return None


def _spell(text: str, encoding: str) -> str:
    """The text in characters that the terminal has, and question marks for all others."""
    if os.environ.get("TERM") != "linux":
        with suppress(UnicodeEncodeError):
            return text.encode(encoding).decode(encoding)
    return text.translate(SIMPLE).encode(encoding, "replace").decode(encoding)


def _paint(window: Any, page: Page, styles: list[int]) -> None:
    window.erase()
    for row in range(page.rows):
        for column, text, style in page.runs(row):
            window.addstr(row, column, _spell(text, window.encoding), styles[style])


def run_browser(
    root: Screen, target: str, *, theme: Theme, colors: bool, fern: bool
) -> Action | None:
    """Show the lists until the user picks something or leaves."""
    import curses

    cell = ask_for_pictures() if colors else None

    def loop(window: Any, pictures: Pictures) -> Action | None:
        with suppress(curses.error):
            curses.curs_set(0)
        if _WINDOWS:
            window.encoding = "utf-8"
        styles = _styles(curses, theme, colors)
        size = cell or cell_size()
        tall = size.tall if size is not None else 1.0
        browser, view = Browser(root), View(target, fern, cell is not None, tall)
        began = touched = time.monotonic()
        while True:
            now = time.monotonic()
            rows, columns = window.getmaxyx()
            view.pass_time(now - began, browser, columns - 1, rows)
            page = compose(browser, view, columns - 1, rows)
            _paint(window, page, styles)
            pictures.show(page.backdrop, window.refresh)
            pause = _PAUSE_AFTER if fern and columns > TWO_SIDES else _SETTLED_AFTER
            window.timeout(_FRAME if now - touched < pause else -1)
            key = _read_key(window)
            if key is None:
                continue
            if key == curses.KEY_RESIZE:
                pictures.forget()
                if _WINDOWS:
                    curses.resize_term(0, 0)
            touched = time.monotonic()
            view.breeze.gust(view.time, 0.18, 0.9)
            done, action = _press(browser, view, key, curses)
            if done:
                return action

    def with_pictures(window: Any) -> Action | None:
        with Pictures(cell, theme) as pictures:
            return loop(window, pictures)

    try:
        if not _WINDOWS:
            curses.set_escdelay(25)
        with ending_in_order():
            return curses.wrapper(with_pictures)
    except curses.error as error:
        raise TerminalError(str(error)) from error
