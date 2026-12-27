"""Start the optional MCP server."""

from __future__ import annotations

import os
import signal
import sys

import typer

from kicad_terrarium.commands.common import console, fail
from kicad_terrarium.commands.layout import Layout
from kicad_terrarium.commands.overview import Explained
from kicad_terrarium.core.netlist import leave_nothing

_GUIDE = "https://github.com/m0-hassan/kicad-terrarium/blob/main/docs/agents.md"


def _end_at_once(number: int, _frame: object) -> None:
    """Stop the server while it waits for a request, which it does in a thread that can't stop.

    The tools only read, so there is nothing to put back.
    """
    leave_nothing()
    os._exit(128 + number)


def mcp() -> None:
    """Give an AI agent the checks and previews as tools, over MCP."""
    try:
        from kicad_terrarium.server import build_server
    except ModuleNotFoundError as error:
        if (error.name or "").partition(".")[0] != "mcp":
            raise
        fail(
            "the MCP server needs an extra package and Python 3.11 or newer; install "
            "'kicad-terrarium[mcp]'"
        )
    if sys.stdin.isatty():
        page = Layout(console(stderr=True))
        page.text("This is for an AI agent, which starts it itself. How to set that up:")
        page.text(_GUIDE)
        page.gap()
        page.text("Ctrl+C stops it.", "dim")
        page.show()
    for number in (signal.SIGINT, signal.SIGTERM):
        if signal.getsignal(number) != signal.SIG_IGN:
            signal.signal(number, _end_at_once)
    build_server().run()


def register(app: typer.Typer) -> None:
    app.command(cls=Explained)(mcp)
