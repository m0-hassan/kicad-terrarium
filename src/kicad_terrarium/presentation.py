"""The few words and colors that every command uses."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from enum import Enum

from rich.console import Console
from rich.theme import Theme as Styles

from kicad_terrarium.core.config import Theme

GREENS = {
    Theme.DARK: (22, 65, 65, 71, 107, 114, 150, 193),
    Theme.LIGHT: (151, 108, 71, 65, 65, 64, 28, 22),
}
GOLD = {Theme.DARK: 179, Theme.LIGHT: 136}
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


def detect_theme(requested: Theme) -> Theme:
    """The theme that was asked for, or what the terminal says about its background."""
    if requested is not Theme.AUTO:
        return requested
    colorfgbg = os.environ.get("COLORFGBG", "")
    try:
        background = int(colorfgbg.split(";")[-1])
    except ValueError:
        background = -1
    return Theme.LIGHT if 7 <= background <= 15 else Theme.DARK


def make_console(mode: ColorMode, theme: Theme = Theme.AUTO, *, stderr: bool = False) -> Console:
    """A console for one stream. Piped text isn't wrapped, so scripts get whole lines."""
    force_terminal: bool | None = None
    if mode is ColorMode.ALWAYS:
        force_terminal = True
    elif mode is ColorMode.NEVER or "NO_COLOR" in os.environ:
        force_terminal = False
    stream = sys.stderr if stderr else sys.stdout
    shown = detect_theme(theme)
    return Console(
        force_terminal=force_terminal,
        highlight=False,
        stderr=stderr,
        soft_wrap=not stream.isatty(),
        theme=Styles({name: f"color({numbers[shown]})" for name, numbers in _COLORS.items()}),
    )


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
