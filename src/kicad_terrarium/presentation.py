"""Terminal identity, restrained status language, and color policy."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from enum import Enum

from rich.console import Console
from rich.text import Text

from kicad_terrarium.core.config import Theme

DARK_COLORS = ("#b7d88a", "#98ca83", "#79bc7c", "#5dad74", "#469e6b", "#2f8f62")
LIGHT_COLORS = ("#183d2b", "#204b35", "#295940", "#346446", "#436b49", "#51734b")
BANNER_LINES = (
    "   __                            _               ",
    "  / /____  ______________ ______(_)_  ______ ___ ",
    " / __/ _ \\/ ___/ ___/ __ `/ ___/ / / / / __ `__ \\",
    "/ /_/  __/ /  / /  / /_/ / /  / / /_/ / / / / / /",
    "\\__/\\___/_/  /_/   \\__,_/_/  /_/\\__,_/_/ /_/ /_/ ",
    "                                                 ",
)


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


def make_console(mode: ColorMode, *, stderr: bool = False) -> Console:
    """A console for one stream. Piped text isn't wrapped, so scripts get whole lines."""
    force_terminal: bool | None = None
    if mode is ColorMode.ALWAYS:
        force_terminal = True
    elif mode is ColorMode.NEVER or "NO_COLOR" in os.environ:
        force_terminal = False
    stream = sys.stderr if stderr else sys.stdout
    return Console(
        force_terminal=force_terminal,
        highlight=False,
        stderr=stderr,
        soft_wrap=not stream.isatty(),
    )


def render_banner(theme: Theme = Theme.AUTO) -> Text:
    """Terrarium's name in a botanical gradient, darker on a light background."""
    colors = LIGHT_COLORS if detect_theme(theme) is Theme.LIGHT else DARK_COLORS
    rendered = Text()
    for line, color in zip(BANNER_LINES, colors, strict=True):
        rendered.append(line + "\n", style=color)
    return rendered


@dataclass(frozen=True)
class Status:
    label: str
    style: str


DONE = Status("done", "green")
PLAN = Status("plan", "yellow")
WARNING = Status("warning", "yellow")
ERROR = Status("error", "red")
UNCHANGED = Status("unchanged", "dim")


def outcome(changed: object, *, dry_run: bool) -> Status:
    """The label for work that is done, only planned, or not needed."""
    return UNCHANGED if not changed else PLAN if dry_run else DONE


def counted(number: int, noun: str) -> str:
    """``1 symbol``, ``2 symbols``, ``2 libraries``."""
    if number == 1:
        return f"1 {noun}"
    return f"{number} {noun[:-1]}ies" if noun.endswith("ry") else f"{number} {noun}s"


def status_line(status: Status, message: str) -> Text:
    """Color only a compact semantic label; keep the useful text neutral."""
    output = Text()
    output.append(f"{status.label:<10}", style=status.style)
    output.append(message)
    return output
