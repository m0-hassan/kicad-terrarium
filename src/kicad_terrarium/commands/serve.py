"""Start the optional MCP server."""

from __future__ import annotations

import typer

from kicad_terrarium.commands.common import fail
from kicad_terrarium.commands.overview import Explained


def mcp() -> None:
    """Let an AI assistant use kt's checks and previews over MCP. It can't write."""
    try:
        from kicad_terrarium.server import build_server
    except ModuleNotFoundError as error:
        if (error.name or "").partition(".")[0] != "mcp":
            raise
        fail(
            "the MCP server needs an extra package and Python 3.11 or newer; install "
            "'kicad-terrarium[mcp]'"
        )
    build_server().run()


def register(app: typer.Typer) -> None:
    app.command(cls=Explained)(mcp)
