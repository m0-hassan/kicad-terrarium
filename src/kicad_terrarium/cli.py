"""Typer application assembly; implementation lives in cohesive command groups."""

from __future__ import annotations

import sys

import typer

from kicad_terrarium import __version__
from kicad_terrarium.commands import browser, inspect, seal, serve, setup, transfer
from kicad_terrarium.commands.common import configure, console, saved_settings
from kicad_terrarium.commands.overview import SENTENCE, Overview
from kicad_terrarium.commands.welcome import welcome
from kicad_terrarium.core.config import Theme
from kicad_terrarium.core.sexpr import forget_parsed
from kicad_terrarium.presentation import ColorMode

app = typer.Typer(
    name="kicad-terrarium",
    cls=Overview,
    help=(
        "Your KiCad project, complete on any computer. kt finds the parts that others don't "
        "have, copies them into the project, and checks that pins, pads and datasheets match."
    ),
    epilog=(
        "Exit codes: 0 done, or only warnings; 1 a check found a problem, or seal left one; "
        "2 kt could not go on; 130 stopped with Ctrl-C."
    ),
    no_args_is_help=False,
    pretty_exceptions_show_locals=False,
)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        help="Print the installed version and exit.",
        is_eager=True,
    ),
    color: ColorMode = typer.Option(
        ColorMode.AUTO,
        "--color",
        help="When to use colors: auto, always, or never. NO_COLOR works too.",
        is_eager=True,
    ),
    theme: Theme | None = typer.Option(
        None,
        "--theme",
        help="Colors for a dark or a light terminal: auto, dark, or light.",
        is_eager=True,
    ),
) -> None:
    """Configure output once, before dispatching a command."""
    if version:
        typer.echo(f"kicad-terrarium {__version__}")
        raise typer.Exit()
    configure(color, theme)
    ctx.call_on_close(forget_parsed)
    if ctx.invoked_subcommand is None:
        if sys.stdout.isatty():
            settings = saved_settings()
            welcome(console(), theme or settings.theme, fern=settings.fern)
        else:
            typer.echo(f"kicad-terrarium {__version__}  {SENTENCE}\nkt --help lists the commands")


inspect.register(app)
seal.register(app)
transfer.register(app)
setup.register(app)
browser.register(app)
serve.register(app)
