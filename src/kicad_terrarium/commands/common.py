"""Shared CLI boundaries: runtime output, project discovery, and failures."""

from __future__ import annotations

import io
import json
import os
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

import typer
from rich.console import Console

from kicad_terrarium.core import report
from kicad_terrarium.core.config import CONFIG_PATH, Config, Theme, load_config, relative_paths
from kicad_terrarium.core.io import MutationError, OperationPlan, home_path
from kicad_terrarium.core.project import ProjectError, find_root, locate_root, require_own_root
from kicad_terrarium.presentation import (
    ERROR,
    PLAN,
    ColorMode,
    Status,
    counted,
    make_console,
    status_line,
)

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
    None, help="The project's folder or its top .kicad_sch; defaults to the project here."
)
DRY_RUN_OPTION = typer.Option(False, "--dry-run", help="Show the exact plan; write nothing.")
JSON_OPTION = typer.Option(
    False,
    "--json",
    help="Print one JSON object instead of text.",
    callback=_start_json,
    is_eager=True,
)


def configure(color: ColorMode, theme: Theme | None = None) -> None:
    """Set up the output. Piped text on Windows can't hold every character, such as an ohm sign."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    runtime.json_command = None
    runtime.color = color
    runtime.theme = theme
    runtime.console = make_console(color)
    runtime.error_console = make_console(color, stderr=True)


def console(*, stderr: bool = False) -> Console:
    """Where text for people goes. With ``--json`` it goes nowhere."""
    if runtime.json_command is not None:
        return Console(file=io.StringIO())
    if stderr:
        if runtime.error_console is None:
            runtime.error_console = make_console(runtime.color, stderr=True)
        return runtime.error_console
    if runtime.console is None:
        runtime.console = make_console(runtime.color)
    return runtime.console


def say(status: Status, message: str, *, stderr: bool = False) -> None:
    """Print one line that starts with a status."""
    console(stderr=stderr).print(status_line(status, message))


def fail(message: str, *, code: int = 2) -> NoReturn:
    """Stop because the command can't go on. A failed check exits with 1 instead."""
    say(ERROR, message, stderr=True)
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


def _root_sheet(value: Path | None) -> Path:
    try:
        return find_root(full_home(value) if value is not None else Path.cwd())
    except ProjectError as error:
        if value is not None:
            fail(str(error))
        fail("give a root .kicad_sch, or run inside a directory with one KiCad project")


def resolve_root(value: Path | None, *, writing: bool = False) -> Path:
    """The sheet to work on. ``writing`` also checks that kt may change its project."""
    sheet = _root_sheet(value)
    with fail_on_error():
        return require_own_root(sheet).sheet if writing else locate_root(sheet)


def short_path(path: Path) -> str:
    """A path as people write it: from ``~``, and without ``..`` where that is the same."""
    home = Path.home()
    if ".." in path.parts:
        plain = Path(os.path.normpath(path))
        path = plain if plain.resolve() == path.resolve() else path
    if path == home:
        return "~"
    if path.is_relative_to(home):
        return f"~/{path.relative_to(home)}"
    return str(path)


def apply_plan(plan: OperationPlan, *, dry_run: bool) -> None:
    """Carry a plan out, or only show it."""
    if dry_run:
        for change in plan.changes:
            say(PLAN, f"{change.description}  {short_path(change.path)}")
        return
    saved = sum(change.expected_digest is not None for change in plan.changes)
    try:
        with fail_on_error():
            plan.apply()
    except KeyboardInterrupt:
        fail("stopped; every file is back the way it was", code=130)
    if saved:
        console().print(f"[dim]kept {counted(saved, 'backup')} (*.bak) beside what changed[/dim]")
