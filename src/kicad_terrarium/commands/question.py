"""What kt asks: a name for the copied libraries, and whether to seal a design with mistakes."""

from __future__ import annotations

import sys
from collections.abc import Sequence

import typer

from kicad_terrarium.commands.common import console, fail, runtime
from kicad_terrarium.commands.findings import show_findings
from kicad_terrarium.commands.layout import Layout
from kicad_terrarium.core.managed import USUAL_NAME, USUAL_PREFIX, prefix_for
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.presentation import ATTENTION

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


def ask_about_mistakes(project: str, mistakes: Sequence[Diagnostic], audit: str) -> None:
    """Show what is wrong with a design, and stop unless somebody seals it all the same.

    ``audit`` is the command that says more about it. Enter stops.
    """
    page = Layout(console())
    page.headline(project, "has something to fix", ATTENTION)
    show_findings(page, mistakes)
    page.gap()
    page.text("kt seal can't fix this.", "dim")
    page.steps({audit: "shows everything that it found"})
    page.show()
    try:
        goes_on = typer.confirm("  Seal it anyway?", default=False)
    except typer.Abort:
        fail("stopped; nothing was changed", code=130)
    if not goes_on:
        page = Layout(console())
        page.text("Nothing was changed.", "dim")
        page.show()
        raise typer.Exit(code=1)
