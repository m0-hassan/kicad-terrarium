"""Shared CLI boundaries: runtime output, project discovery, and failures."""

from __future__ import annotations

import io
import json
import os
import shlex
import sys
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from subprocess import list2cmdline
from typing import NoReturn

import typer
from rich.console import Console

from kicad_terrarium.commands.layout import Layout
from kicad_terrarium.core import report
from kicad_terrarium.core.config import (
    CONFIG_PATH,
    Config,
    ConfigError,
    Theme,
    load_config,
    relative_paths,
)
from kicad_terrarium.core.io import MutationError, OperationPlan, PlannedChange, home_path
from kicad_terrarium.core.models import DEFAULT_LEVEL, Level
from kicad_terrarium.core.project import (
    find_root,
    locate_root,
    project_file_of,
    require_own_root,
)
from kicad_terrarium.presentation import ERROR, ColorMode, Status, make_console

SHORT_LIST = 8


@dataclass
class Runtime:
    color: ColorMode = ColorMode.AUTO
    theme: Theme | None = None
    console: Console | None = None
    error_console: Console | None = None
    json_command: str | None = None


runtime = Runtime()


def _start_json(ctx: typer.Context, value: bool) -> bool:
    if value:
        runtime.json_command = ctx.info_name
    return value


PROJECT_ARGUMENT = typer.Argument(
    None,
    metavar="PROJECT",
    help="The project's folder or its top .kicad_sch; defaults to the project here.",
)
DRY_RUN_OPTION = typer.Option(False, "--dry-run", help="Show the exact plan; write nothing.")
JSON_OPTION = typer.Option(
    False,
    "--json",
    help="Print one JSON object instead of text.",
    callback=_start_json,
    is_eager=True,
)


def saved_settings() -> Config:
    """The user's settings for how things look. A mistake in them is no reason to stop here."""
    try:
        return load_config()
    except ConfigError:
        return Config()


def configure(color: ColorMode, theme: Theme | None = None) -> None:
    """Set up the output. Piped text on Windows can't hold every character, such as an ohm sign."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    runtime.json_command = None
    runtime.color = color
    runtime.theme = theme
    runtime.console = runtime.error_console = None


def console(*, stderr: bool = False) -> Console:
    """Where text for people goes. With ``--json`` it goes nowhere."""
    if runtime.json_command is not None:
        return Console(file=io.StringIO())
    ready = runtime.error_console if stderr else runtime.console
    if ready is not None:
        return ready
    theme = runtime.theme or saved_settings().theme
    ready = make_console(runtime.color, theme, stderr=stderr)
    if stderr:
        runtime.error_console = ready
    else:
        runtime.console = ready
    return ready


def say(status: Status, message: str, *, stderr: bool = False, framed: bool = False) -> None:
    """Print one line that starts with a status."""
    page = Layout(console(stderr=stderr))
    page.rows({status.label: message}, label=status.style)
    page.show(framed=framed)


def fail(message: str, *, code: int = 2) -> NoReturn:
    """Stop because the command can't go on. A failed check exits with 1 instead."""
    say(ERROR, message, stderr=True, framed=True)
    emit({"error": message}, ok=False)
    raise typer.Exit(code=code)


@contextmanager
def fail_on_error(action: str = "") -> Iterator[None]:
    """Stop with a message when something goes wrong that kt expects to happen."""
    try:
        yield
    except (OSError, ValueError, MutationError) as error:
        fail(f"cannot {action}: {error}" if action else str(error))


def emit(data: Mapping[str, object], *, ok: bool = True) -> None:
    """Print the result as JSON when ``--json`` was given, and nothing otherwise."""
    if runtime.json_command is not None:
        result = report.envelope(runtime.json_command, ok, data)
        text = json.dumps(result, indent=2, ensure_ascii=False)
        try:
            text.encode(sys.stdout.encoding or "utf-8")
        except UnicodeEncodeError:
            text = json.dumps(result, indent=2)
        typer.echo(text)


def full_home(value: Path) -> Path:
    """A path given on the command line, with its ``~`` filled in."""
    with fail_on_error():
        return home_path(value)


def load_user_config(*, allow_relative: bool = False) -> Config:
    """The saved settings. Commands that use the saved folders need full paths."""
    with fail_on_error():
        config = load_config()
    relative = relative_paths(config)
    if relative and not allow_relative:
        fail(
            f"{short_path(CONFIG_PATH)} has a path that depends on the current folder: "
            f"{', '.join(map(str, relative))}; run 'kt init' with the full path",
        )
    return config


def find_sheet(value: Path | None) -> Path:
    """The root sheet of the project that is named, or of the one here."""
    here = "this folder" if value is None else ""
    return find_root(full_home(value) if value is not None else Path.cwd(), here)


def resolve_root(value: Path | None, *, writing: bool = False) -> Path:
    """The sheet to work on. ``writing`` also checks that kt may change its project."""
    with fail_on_error():
        sheet = find_sheet(value)
        return require_own_root(sheet).sheet if writing else locate_root(sheet)


def on_project(command: str, value: Path | None, level: Level = DEFAULT_LEVEL) -> str:
    """A command to type next, for the same project and level that somebody has just named.

    The project isn't named again if it is the one here, which every command takes anyway.
    """
    words = [command]
    if value is not None and not _is_here(value):
        written = str(value)
        words.append(list2cmdline([written]) if os.name == "nt" else shlex.quote(written))
    if level is not DEFAULT_LEVEL:
        words.append(f"--level {level.value}")
    return " ".join(words)


def _is_here(value: Path) -> bool:
    """Whether a command without a project would work on this one."""
    try:
        return locate_root(find_sheet(None)) == locate_root(find_sheet(value))
    except (OSError, ValueError):
        return False


def short_path(path: Path) -> str:
    """A path as people write it: from ``~``, and without ``..`` where that is the same."""
    home = Path.home()
    if ".." in path.parts:
        plain = Path(os.path.normpath(path))
        path = plain if plain.resolve() == path.resolve() else path
    if path == home:
        return "~"
    if path.is_relative_to(home):
        return f"~/{path.relative_to(home).as_posix()}"
    return str(path)


def project_name(root: Path) -> str:
    """What people call the project that a root sheet belongs to."""
    return project_file_of(root).stem


def path_from(folder: Path, path: Path) -> str:
    """A path as short as it gets: from the project's folder if it lies in there."""
    return path.relative_to(folder).as_posix() if path.is_relative_to(folder) else short_path(path)


def carry_out(plan: OperationPlan) -> None:
    """Write what was planned, or leave every file as it was."""
    try:
        with fail_on_error():
            plan.apply()
    except KeyboardInterrupt:
        fail("stopped; every file is back the way it was", code=130)


def show_plan(page: Layout, changes: Iterable[PlannedChange], folder: Path) -> None:
    """The files that would be new, changed or removed."""
    paths: dict[str, list[str]] = {"new": [], "changed": [], "removed": []}
    for change in changes:
        kept = "new" if change.expected_digest is None else "changed"
        kind = "removed" if change.kind == "delete" else kept
        paths[kind].append(path_from(folder, change.path))
    page.rows({kind: ", ".join(found) for kind, found in paths.items() if found})
    page.gap()
    page.text("Nothing is written yet.", "dim")


def show_backups(page: Layout, changes: Iterable[PlannedChange]) -> None:
    """Where the old versions are."""
    saved = sum(change.expected_digest is not None for change in changes)
    if saved == 1:
        page.text("The file that changed has a .bak beside it, for you to delete later.", "dim")
    elif saved:
        kept = f"The {saved} files that changed have a .bak beside them"
        page.text(f"{kept}, for you to delete later.", "dim")
