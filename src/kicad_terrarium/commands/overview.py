"""What kt can do, in the few words that its help and its welcome share."""

from __future__ import annotations

from typing import Any

from typer.core import TyperCommand, TyperGroup

from kicad_terrarium.commands.common import configure, console
from kicad_terrarium.commands.layout import INDENT, Layout
from kicad_terrarium.core.config import Theme
from kicad_terrarium.presentation import GOOD, ColorMode
from kicad_terrarium.terminal import open_streams

SENTENCE = "your KiCad project, complete on any computer"
COMMANDS = {
    "check and complete a project": {
        "verify": "find the parts that others don't have",
        "audit": "compare symbols, footprints and datasheets",
        "circuit": "show what every pin leads to",
        "seal": "copy the missing parts into the project",
        "scan": "count the parts from each library",
    },
    "move parts around": {
        "browse": "walk through your parts",
        "list": "list projects, libraries or symbols",
        "pluck": "copy a part into a project",
        "sprout": "copy a part into your vault",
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

    The versions of Typer write arguments in different ways, so kt does that itself. Some of
    them put a backslash before the bracket of a default.
    """

    def format_help(self, ctx: Any, formatter: Any) -> None:
        page = Layout(console())
        arguments: dict[str, str] = {}
        options: dict[str, str] = {}
        for param in self.get_params(ctx):
            record = param.get_help_record(ctx)
            if record is None:
                continue
            words = record[1].replace("\\[", "[")
            if param.param_type_name == "option":
                options[record[0]] = words
            else:
                name = param.metavar or str(param.name).upper()
                arguments[name if param.required else f"[{name}]"] = words
        page.headline(ctx.command_path, " ".join(arguments), "dim")
        page.text(self.help or "")
        page.gap()
        page.rows(arguments)
        page.title("options", style="dim")
        page.rows(options, indent=INDENT)
        _print_help(page)


class Overview(TyperGroup):
    """The commands in groups instead of one long list."""

    def main(self, *args: Any, **kwargs: Any) -> Any:
        open_streams()
        return super().main(*args, **kwargs)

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
