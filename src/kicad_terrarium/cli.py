"""Typer application assembly; implementation lives in cohesive command groups."""

from __future__ import annotations

import sys

import typer

from kicad_terrarium import __version__
from kicad_terrarium.commands import browser, inspect, serve, setup, transfer
from kicad_terrarium.commands.common import configure, console
from kicad_terrarium.core.config import ConfigError, Theme, load_config
from kicad_terrarium.core.sexpr import forget_parsed
from kicad_terrarium.presentation import ColorMode, render_banner

app = typer.Typer(
    name="kicad-terrarium",
    help=(
        "A fast, local-first KiCad library workflow: find custom symbols in a few "
        "keystrokes, then seal and audit a self-contained professional handoff."
    ),
    epilog=(
        "Exit codes: 0 done, or only warnings; 1 a check found a problem, or seal left one; "
        "2 kt could not go on; 130 stopped with Ctrl-C."
    ),
    no_args_is_help=False,
    pretty_exceptions_show_locals=False,
)


def _saved_theme() -> Theme:
    try:
        return load_config().theme
    except ConfigError:
        return Theme.AUTO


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
        help="Color policy: auto, always, or never (NO_COLOR is respected).",
    ),
    theme: Theme | None = typer.Option(
        None,
        "--theme",
        help="Background-aware botanical palette: auto, dark, or light.",
    ),
) -> None:
    """Configure output once, before dispatching a command."""
    if version:
        typer.echo(f"kicad-terrarium {__version__}")
        raise typer.Exit()
    configure(color)
    ctx.call_on_close(forget_parsed)
    if ctx.invoked_subcommand is None:
        if sys.stdout.isatty():
            console().print(render_banner(theme or _saved_theme()))
        console().print(
            f"kicad-terrarium {__version__}  "
            "[dim]custom symbols in; self-contained projects out[/dim]"
        )
        console().print("kt --help lists the commands")


inspect.register(app)
transfer.register(app)
setup.register(app)
browser.register(app)
serve.register(app)
