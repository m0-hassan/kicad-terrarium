"""The few words and colors that every command uses."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from enum import Enum

from rich.console import Console
from rich.theme import Theme as Styles

from kicad_terrarium.core.config import Theme
from kicad_terrarium.terminal import has_light_background

GREENS = {
    Theme.DARK: (22, 65, 65, 71, 107, 114, 150, 193),
    Theme.LIGHT: (108, 108, 65, 65, 65, 28, 22, 22),
}
GOLD = {Theme.DARK: 179, Theme.LIGHT: 130}
GREY = {Theme.LIGHT: 242}
GOOD, ATTENTION, WRONG = "good", "attention", "wrong"
_COLORS = {
    GOOD: {Theme.DARK: 114, Theme.LIGHT: 28},
    ATTENTION: GOLD,
    WRONG: {Theme.DARK: 173, Theme.LIGHT: 124},
}


class ColorMode(str, Enum):
    AUTO = "auto"
    ALWAYS = "always"
    NEVER = "never"


def detect_theme(requested: Theme, console: Console) -> Theme:
    """The theme that was asked for, or the one that fits the background of the terminal."""
    if requested is not Theme.AUTO:
        return requested
    light = console.color_system is not None and has_light_background()
    return Theme.LIGHT if light else Theme.DARK


def _styles(theme: Theme) -> Styles:
    """What the names of styles look like. Dim text would be too weak on a light background."""
    colors = {name: numbers[theme] for name, numbers in _COLORS.items()}
    if theme in GREY:
        colors["dim"] = GREY[theme]
    return Styles({name: f"color({number})" for name, number in colors.items()})


def _size_instead_of_zero() -> tuple[int | None, int | None]:
    """The real size for a shell that says 0 columns or lines, as zsh does in a script.

    Rich takes that literally and prints nothing at all.
    """
    size = shutil.get_terminal_size()
    width = size.columns if os.environ.get("COLUMNS") == "0" else None
    return width, size.lines if os.environ.get("LINES") == "0" else None


def make_console(mode: ColorMode, theme: Theme = Theme.AUTO, *, stderr: bool = False) -> Console:
    """A console for one stream. Piped text isn't wrapped, so scripts get whole lines."""
    force_terminal: bool | None = None
    if mode is ColorMode.ALWAYS:
        force_terminal = True
    elif mode is ColorMode.NEVER or "NO_COLOR" in os.environ:
        force_terminal = False
    stream = sys.stderr if stderr else sys.stdout
    width, height = _size_instead_of_zero()
    console = Console(
        force_terminal=force_terminal,
        highlight=False,
        stderr=stderr,
        soft_wrap=not stream.isatty(),
        width=width,
        height=height,
    )
    console.push_theme(_styles(detect_theme(theme, console)))
    return console


@dataclass(frozen=True)
class Status:
    label: str
    style: str


WARNING = Status("warning", ATTENTION)
ERROR = Status("error", WRONG)
UNCHANGED = Status("unchanged", "dim")


def counted(number: int, noun: str) -> str:
    """``1 symbol``, ``2 symbols``, ``2 libraries``."""
    if number == 1:
        return f"1 {noun}"
    return f"{number} {noun[:-1]}ies" if noun.endswith("ry") else f"{number} {noun}s"
