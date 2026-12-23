"""What the browser looks like: a page of styled characters, and the terminal that shows it."""

from __future__ import annotations

import textwrap
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from kicad_terrarium.core.browse import Action, Browser, Screen
from kicad_terrarium.core.config import Theme
from kicad_terrarium.core.fern import Breeze, draw_fern
from kicad_terrarium.core.library import SymbolSource, source_definitions
from kicad_terrarium.core.sketch import Sketch, draw_sketch, read_sketch
from kicad_terrarium.core.strokes import Canvas
from kicad_terrarium.presentation import counted, detect_theme

SMALLEST = (38, 8)
TWO_SIDES = 64
SHADES = 8
PLAIN, STRONG, QUIET, MARK, PIN, LEAF = range(6)
_GREENS = {
    Theme.DARK: (22, 65, 65, 71, 107, 114, 150, 193),
    Theme.LIGHT: (151, 108, 71, 65, 65, 64, 28, 22),
}
_GOLD = {Theme.DARK: 179, Theme.LIGHT: 136}
_PAUSE_AFTER = 90.0
_FRAME = 100


class TerminalError(RuntimeError):
    """The terminal can't show a full-screen view."""


def leaf(tone: float) -> int:
    """The style for a green from dark (0) to bright (1)."""
    return LEAF + min(SHADES - 1, max(0, int(tone * SHADES)))


def _glyphs(text: str) -> list[tuple[str, int]]:
    """The characters of a text and how many columns each takes, accents with their letter."""
    glyphs: list[tuple[str, int]] = []
    for char in text:
        if unicodedata.combining(char) and glyphs:
            glyphs[-1] = glyphs[-1][0] + char, glyphs[-1][1]
        elif char.isprintable():
            glyphs.append((char, 2 if unicodedata.east_asian_width(char) in "WF" else 1))
        else:
            glyphs.append(("?", 1))
    return glyphs


class Page:
    """One screenful. What is put later covers what was there.

    A character that is two columns wide leaves an empty text in its second one.
    """

    def __init__(self, columns: int, rows: int) -> None:
        self.columns = columns
        self.rows = rows
        self.cells: dict[tuple[int, int], tuple[str, int]] = {}

    def put(
        self, column: int, row: int, text: str, style: int = PLAIN, end: int | None = None
    ) -> int:
        """Write a text, cut off with dots before ``end``. Returns the column after it."""
        room = (self.columns if end is None else min(end, self.columns)) - column
        glyphs = _glyphs(text)
        if sum(width for _char, width in glyphs) > room:
            while glyphs and (glyphs[-1][0] == " " or sum(w for _c, w in glyphs) > room - 2):
                glyphs.pop()
            glyphs += [(".", 1)] * min(2, max(0, room))
        for char, width in glyphs:
            if 0 <= row < self.rows:
                self.cells[column, row] = char, style
                if width == 2:
                    self.cells[column + 1, row] = "", style
            column += width
        return column

    def clear(self, left: int, right: int, row: int) -> None:
        for column in range(left, right):
            self.cells.pop((column, row), None)

    def lay(self, canvas: Canvas, left: int, top: int, style: Callable[[float], int]) -> None:
        for (column, row), cell in canvas.cells.items():
            self.put(left + column, top + row, cell.char, style(cell.tone))

    def runs(self, row: int) -> Iterator[tuple[int, str, int]]:
        """The row as pieces of one style each, without its blank parts."""
        start, text, style = 0, "", PLAIN
        for column in range(self.columns):
            char, found = self.cells.get((column, row), (None, PLAIN))
            if text and (char is None or found != style):
                yield start, text, style
                text = ""
            if char:
                if not text:
                    start, style = column, found
                text += char
        if text:
            yield start, text, style

    def text(self) -> str:
        """The page without its styles."""
        lines = (
            "".join(
                self.cells.get((column, row), (" ", PLAIN))[0] for column in range(self.columns)
            )
            for row in range(self.rows)
        )
        return "\n".join(line.rstrip() for line in lines)


@dataclass
class View:
    """What a page shows besides the list."""

    target: str
    fern: bool = True
    typing: bool = False
    breeze: Breeze = field(default_factory=Breeze)
    time: float = 0.0
    low: float = 1.0

    def pass_time(self, now: float, browser: Browser) -> None:
        """The lower frond makes room for the picture of a part and comes back after it."""
        step = (now - self.time) / 0.5
        showing = browser.selected is not None and browser.selected.part is not None
        self.low = max(0.0, self.low - step) if showing else min(1.0, self.low + step)
        self.time = now
        self.breeze.plan(now)


_definitions = lru_cache(maxsize=4)(source_definitions)


@lru_cache(maxsize=64)
def _sketch(part: SymbolSource) -> Sketch | None:
    """What the part looks like. A part that can't be drawn just has no picture."""
    try:
        return read_sketch(part.symbol, _definitions(part.library))
    except (OSError, ValueError, KeyError, ArithmeticError):
        return None


@lru_cache(maxsize=8)
def _picture(part: SymbolSource, columns: int, rows: int) -> Canvas | None:
    sketch = _sketch(part)
    return None if sketch is None else draw_sketch(sketch, columns, rows)


def _draw_header(page: Page, browser: Browser, view: View) -> None:
    name = "kicad-terrarium"
    for offset, char in enumerate(name):
        page.put(2 + offset, 0, char, leaf(0.45 + 0.5 * offset / len(name)))
    into = f"into {view.target}"
    if len(into) + len(name) + 8 < page.columns:
        page.put(page.columns - len(into) - 2, 0, "into ", QUIET)
        page.put(page.columns - len(view.target) - 2, 0, view.target)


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
    if item is not None:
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


def _draw_words(page: Page, part: SymbolSource, sketch: Sketch, left: int, bottom: int) -> int:
    """Name, description, pins and footprint at the foot of the picture."""
    right = page.columns - 2
    about = textwrap.wrap(sketch.description, right - left)
    if len(about) > 2:
        about = [about[0], about[1][: right - left - 3].rstrip(" ,;") + " .."]
    facts = [counted(sketch.pin_count, "pin")]
    if sketch.units > 1:
        facts.append(counted(sketch.units, "unit"))
    facts.append(sketch.footprint.rpartition(":")[2] or "no footprint")
    lines = [(part.symbol, STRONG), *((line, QUIET) for line in about), ("  ".join(facts), PLAIN)]
    top = bottom - len(lines)
    for row, (line, style) in enumerate(lines, top):
        page.clear(left - 1, right + 2, row)
        page.put(left, row, line, style, right)
    page.clear(left - 1, right + 2, top - 1)
    return top - 1


_STYLES = (QUIET, PIN, QUIET, PLAIN)


def _draw_part(page: Page, part: SymbolSource, left: int, top: int, bottom: int) -> None:
    """A picture of the part and a few words about it."""
    sketch = _sketch(part)
    if sketch is None:
        return
    bottom = _draw_words(page, part, sketch, left, bottom)
    width = page.columns - 2 - left
    canvas = _picture(part, width, bottom - top)
    if canvas is None or not canvas.cells:
        return
    columns = [column for column, _row in canvas.cells]
    shift = max(0, (width - 14 - max(columns) - min(columns)) // 2)
    under = max(top, bottom - canvas.rows - max(0, bottom - top - canvas.rows) // 4)
    for row in range(canvas.rows):
        inside = [column for column, found in canvas.cells if found == row]
        if inside:
            edges = left + shift + min(inside) - 2, left + shift + max(inside) + 3
            page.clear(max(left, edges[0]), edges[1], under + row)
    page.lay(canvas, left + shift, under, lambda tone: _STYLES[int(tone)])


def compose(browser: Browser, view: View, columns: int, rows: int) -> Page:
    """The whole screen for this moment."""
    page = Page(columns, rows)
    if columns < SMALLEST[0] or rows < SMALLEST[1]:
        page.put(0, 0, "Make this window larger. q quits.")
        return page
    two_sides = columns >= TWO_SIDES and rows >= 16
    end = max(32, columns * 2 // 5) if two_sides else columns - 2
    if two_sides:
        top, left = 1, end + 2
        if view.fern:
            canvas = Canvas(columns - left - 1, rows - top - 2)
            draw_fern(canvas, view.breeze, view.time, view.low)
            page.lay(canvas, left, top, leaf)
        item = browser.selected
        if item is not None and item.part is not None:
            _draw_part(page, item.part, left, top + 1, rows - 2)
    _draw_header(page, browser, view)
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
    if curses.COLORS < 256 or curses.COLOR_PAIRS < SHADES + 3:
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        green = curses.color_pair(1)
        return [*plain[:3], green | curses.A_BOLD, plain[4], *(green | style for style in greens)]
    shown = detect_theme(theme)
    for number, color in enumerate((*_GREENS[shown], _GOLD[shown]), 1):
        curses.init_pair(number, color, -1)
    pairs = [curses.color_pair(number + 1) for number in range(SHADES + 1)]
    return [*plain[:3], pairs[4] | curses.A_BOLD, pairs[SHADES], *pairs[:SHADES]]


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


def _read_key(window: Any) -> int | str | None:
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


def _paint(window: Any, page: Page, styles: list[int]) -> None:
    """Put a page on the terminal, with question marks for what its encoding doesn't have."""
    window.erase()
    for row in range(page.rows):
        for column, text, style in page.runs(row):
            shown = text.encode(window.encoding, "replace").decode(window.encoding)
            window.addstr(row, column, shown, styles[style])


def run_browser(
    root: Screen, target: str, *, theme: Theme, colors: bool, fern: bool
) -> Action | None:
    """Show the lists until the user picks something or leaves."""
    import curses

    def loop(window: Any) -> Action | None:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        styles = _styles(curses, theme, colors)
        browser, view = Browser(root), View(target, fern=fern)
        began = touched = time.monotonic()
        while True:
            now = time.monotonic()
            view.pass_time(now - began, browser)
            rows, columns = window.getmaxyx()
            _paint(window, compose(browser, view, columns - 1, rows), styles)
            moving = fern and columns > TWO_SIDES and now - touched < _PAUSE_AFTER
            window.timeout(_FRAME if moving else -1)
            key = _read_key(window)
            if key is None:
                continue
            touched = time.monotonic()
            view.breeze.gust(view.time, 0.18, 0.9)
            done, action = _press(browser, view, key, curses)
            if done:
                return action

    try:
        curses.set_escdelay(25)
        return curses.wrapper(loop)
    except curses.error as error:
        raise TerminalError(str(error)) from error
