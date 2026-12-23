"""Typer application assembly; implementation lives in cohesive command groups."""

from __future__ import annotations

import sys

import typer

from kicad_terrarium import __version__
from kicad_terrarium.commands import browser, inspect, serve, setup, transfer
from kicad_terrarium.commands.common import configure, console
from kicad_terrarium.commands.welcome import SENTENCE, welcome
from kicad_terrarium.core.config import Config, ConfigError, Theme, load_config
from kicad_terrarium.core.sexpr import forget_parsed
from kicad_terrarium.presentation import ColorMode

app = typer.Typer(
    name="kicad-terrarium",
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


def _saved_settings() -> Config:
    """The user's settings. The welcome works without them."""
    try:
        return load_config()
    except ConfigError:
        return Config()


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
    ),
    theme: Theme | None = typer.Option(
        None,
        "--theme",
        help="Colors for a dark or a light terminal: auto, dark, or light.",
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
            settings = _saved_settings()
            welcome(console(), theme or settings.theme, fern=settings.fern)
        else:
            typer.echo(f"kicad-terrarium {__version__}  {SENTENCE}\nkt --help lists the commands")


inspect.register(app)
transfer.register(app)
setup.register(app)
browser.register(app)
serve.register(app)
