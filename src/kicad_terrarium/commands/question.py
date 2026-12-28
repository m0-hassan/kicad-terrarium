"""The only thing that kt asks: what the copied libraries of a project should be called."""

from __future__ import annotations

import sys

import typer

from kicad_terrarium.commands.common import console, fail, runtime
from kicad_terrarium.commands.layout import Layout
from kicad_terrarium.core.managed import USUAL_NAME, USUAL_PREFIX, prefix_for

NAME_OPTION = typer.Option(
    None,
    "--name",
    help="What the copied libraries begin with in KiCad: NAME__Sensors. The first copy in a "
    f"project decides that.  [default: {USUAL_NAME}]",
    show_default=False,
)


def can_ask() -> bool:
    """Whether somebody is at a terminal, and kt doesn't write to a script or a pipe."""
    return runtime.json_command is None and sys.stdin.isatty() and sys.stdout.isatty()


def _checked_name(name: str) -> str:
    """What somebody typed, or the reason why it can't be a name, and then kt asks again."""
    try:
        prefix_for(name)
    except ValueError as error:
        raise typer.BadParameter(str(error)) from error
    return name


def ask_for_name(copy: str) -> str:
    """What the project's own libraries should be called. Enter takes the usual name.

    ``copy`` is the first of them, with the usual name in front.
    """
    page = Layout(console())
    page.headline("What should the project's own libraries be called in KiCad?", "")
    page.text(
        f"With {USUAL_NAME}, the copy of {copy.removeprefix(USUAL_PREFIX)} is called {copy}. You "
        "choose this once for each project.",
        "dim",
    )
    page.show()
    try:
        return str(typer.prompt("  Name", USUAL_NAME, value_proc=_checked_name))
    except typer.Abort:
        fail("stopped; nothing was changed", code=130)
