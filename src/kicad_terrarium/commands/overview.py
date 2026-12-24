"""What kt can do, in the few words that its help and its welcome share."""

from __future__ import annotations

from typing import Any

from typer.core import TyperCommand, TyperGroup

from kicad_terrarium.commands.common import configure, console
from kicad_terrarium.commands.layout import INDENT, Layout
from kicad_terrarium.core.config import Theme
from kicad_terrarium.presentation import GOOD, ColorMode

SENTENCE = "your KiCad project, complete on any computer"
COMMANDS = {
    "make a project complete": {
        "verify": "find the parts that others don't have",
        "audit": "compare symbols, footprints and datasheets",
        "seal": "copy the missing parts into the project",
        "scan": "count the parts from each library",
    },
    "move parts around": {
        "browse": "walk through your parts",
        "list": "list projects, libraries or symbols",
        "pluck": "copy a symbol into a project",
        "sprout": "copy a project's symbol into your vault",
        "fit": "give resistors and capacitors a footprint",
    },
    "set up": {
        "init": "say where your vault and your projects are",
        "mcp": "let your AI agent use kt",
    },
}
_OPTIONS = {
    "--version": "the installed version",
    "--color": "auto, always or never",
    "--theme": "auto, dark or light",
    "--install-completion": "complete commands with Tab",
}


def _print_help(page: Layout) -> None:
    """Without the last blank line, because Click adds one of its own."""
    for line in page.framed()[:-1]:
        page.console.print(line)


class Explained(TyperCommand):
    """The help of one command: what it is for, and every option with its choices.

    Older versions of Typer put a backslash before the bracket of a default.
    """

    def format_help(self, ctx: Any, formatter: Any) -> None:
        page = Layout(console())
        found = filter(None, (param.get_help_record(ctx) for param in self.get_params(ctx)))
        records = [(name, words.replace("\\[", "[")) for name, words in found]
        options = [record for record in records if record[0].startswith("-")]
        arguments = [record for record in records if record not in options]
        page.headline(ctx.command_path, " ".join(name for name, _words in arguments), "dim")
        page.text(self.help or "")
        page.gap()
        page.rows(arguments)
        page.title("options", style="dim")
        page.rows(options, indent=INDENT)
        _print_help(page)


class Overview(TyperGroup):
    """The commands in groups instead of one long list."""

    def format_help(self, ctx: Any, formatter: Any) -> None:
        color, theme = (ctx.params.get(name) for name in ("color", "theme"))
        configure(ColorMode(color or ColorMode.AUTO), Theme(theme) if theme else None)
        page = Layout(console())
        page.headline("kt", f" {SENTENCE}", "dim")
        for title, commands in COMMANDS.items():
            page.title(title, style="dim")
            page.rows(commands, label=GOOD, indent=INDENT)
        page.title("options", style="dim")
        page.rows(_OPTIONS, value="dim", indent=INDENT)
        page.gap()
        page.text("'kt seal --help' shows the options of a command.", "dim")
        _print_help(page)
