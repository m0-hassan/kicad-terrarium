"""What kt shows without a command: its name, the first steps, and a fern that grows over them."""

from __future__ import annotations

from importlib.util import find_spec

from rich.console import Console
from rich.text import Text

from kicad_terrarium import __version__
from kicad_terrarium.commands.garden import can_move, play
from kicad_terrarium.commands.overview import COMMANDS, SENTENCE
from kicad_terrarium.core.config import Theme
from kicad_terrarium.core.fern import GROWING, Breeze, Wind, draw_fern, root_column, stand
from kicad_terrarium.core.page import QUIET, STRONG, Page, leaf
from kicad_terrarium.core.strokes import Canvas
from kicad_terrarium.presentation import GOLD, GREENS, detect_theme

WORD = (
    "   __                            _",
    "  / /____  ______________ ______(_)_  ______ ___",
    " / __/ _ \\/ ___/ ___/ __ `/ ___/ / / / / __ `__ \\",
    "/ /_/  __/ /  / /  / /_/ / /  / / /_/ / / / / / /",
    "\\__/\\___/_/  /_/   \\__,_/_/  /_/\\__,_/_/ /_/ /_/",
)
_WORDS = {name: words for group in COMMANDS.values() for name, words in group.items()}
_FIRST = ("verify", "audit", "seal", *(("browse",) if find_spec("_curses") else ()))
STEPS = (*((name, _WORDS[name]) for name in _FIRST), ("--help", "all commands"))
COLUMNS, SKY, LEFT = 78, 7, 2
LASTS = 1.8
_WIDE = max(map(len, WORD))


def _calm(_time: float) -> float:
    return 0.15


def _tones(column: int, row: int, age: float) -> float:
    """The word is brighter at its top, and lights up from left to right at the start."""
    lit = min(1.0, max(0.0, 2.6 * age - 1.2 * column / _WIDE))
    return (0.95 - 0.13 * row) * (0.4 + 0.6 * lit)


def compose(columns: int, wind: Wind, age: float = 60.0, *, fern: bool = True) -> Page:
    """The whole welcome, ``age`` seconds after it began."""
    top, word = SKY if fern else 0, WORD if columns > _WIDE + LEFT else ()
    row = top + len(word) + bool(word)
    page = Page(columns, row + len(STEPS) + 2)
    if fern:
        canvas = Canvas(columns - 1, page.rows)
        edge = max(_WIDE + LEFT, root_column(canvas.columns, page.rows) - 12) + 2
        room = tuple([0] * (top - 1) + [edge] * (page.rows - top + 1))
        pose = stand(canvas.columns, page.rows, room)
        draw_fern(canvas, wind, age * GROWING / 1.3, pose=pose, room=room, low=0.0)
        page.lay(canvas, 0, 0, leaf)
    for down, line in enumerate(word):
        for column, char in enumerate(line):
            if char != " ":
                page.put(LEFT + column, top + down, char, leaf(_tones(column, down, age)))
    after = page.put(LEFT, row, f"kt {__version__}", STRONG)
    page.put(after + 2, row, SENTENCE, QUIET)
    for number, (command, words) in enumerate(STEPS, row + 2):
        page.put(LEFT, number, f"kt {command}")
        page.put(LEFT + 13, number, words, QUIET)
    return page


def render(page: Page, theme: Theme) -> Text:
    """A page for Rich."""
    greens = [f"color({number})" for number in GREENS[theme]]
    styles = ["", "bold", "dim", f"bold {greens[3]}", f"color({GOLD[theme]})", *greens]
    text = Text(no_wrap=True)
    for row in range(page.rows):
        end = 0
        for column, piece, style in page.runs(row):
            text.append(" " * (column - end)).append(piece, styles[style])
            end = column + len(piece)
        text.append("\n" if row < page.rows - 1 else "")
    return text


def welcome(console: Console, theme: Theme, *, fern: bool) -> None:
    """Greet somebody at a terminal. Any key ends the movement at once."""
    shown = detect_theme(theme, console)
    columns = min(console.width, COLUMNS)
    page = compose(columns, _calm, fern=fern and columns == COLUMNS)
    if fern and console.height < page.rows + 2:
        page, fern = compose(columns, _calm, fern=False), False
    if fern and columns == COLUMNS and can_move(console):
        breeze = Breeze(2)
        breeze.gust(1.4, 0.7, 1.2)
        play(console, lambda age: render(compose(columns, breeze, age), shown), LASTS)
    else:
        console.print(render(page, shown))
    console.print()
