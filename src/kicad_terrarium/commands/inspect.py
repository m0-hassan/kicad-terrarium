"""Read-only scan, audit, and deep verification commands."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import typer
from rich.markup import escape

from kicad_terrarium.commands.common import (
    JSON_OPTION,
    console,
    emit,
    fail_on_error,
    resolve_root,
    say,
)
from kicad_terrarium.core import report
from kicad_terrarium.core.audit import audit_project
from kicad_terrarium.core.models import DEFAULT_LEVEL, Diagnostic, Level
from kicad_terrarium.core.scan import scan_project
from kicad_terrarium.core.verify import VerificationReport, verify_project
from kicad_terrarium.presentation import DONE, ERROR, WARNING, counted

LEVEL_OPTION = typer.Option(
    DEFAULT_LEVEL,
    "--level",
    help="portable: KiCad's own libraries may stay out. sealed: every source is in the project.",
)


def scan(
    path: Path | None = typer.Argument(
        None,
        help="Root .kicad_sch or project directory; defaults to the project here.",
    ),
    precise: bool = typer.Option(
        False,
        "--precise",
        help="List exact symbol names instead of only per-library counts.",
    ),
    as_json: bool = JSON_OPTION,
) -> None:
    """Show the symbol libraries used across every reachable sheet."""
    root = resolve_root(path)
    with fail_on_error("scan project"):
        result = scan_project(root)
    console().print(
        f"[bold]{escape(root.name)}[/bold]  {counted(len(result.sheets), 'sheet')}, "
        f"{counted(result.placements, 'symbol placement')}"
    )
    for problem in result.problems:
        say(WARNING, problem.message)
    for library, used in result.libraries.items():
        console().print(f"  [bold]{escape(library)}[/bold]  {used.placements}")
        if precise:
            for symbol in sorted(used.names):
                console().print(f"    {escape(symbol)}")
    emit(report.scan_data(result))


def audit(
    root: Path | None = typer.Argument(
        None,
        help="Root .kicad_sch or project directory; defaults to the project here.",
    ),
    precise: bool = typer.Option(False, "--precise", help="Show every finding."),
    level: Level = LEVEL_OPTION,
    as_json: bool = JSON_OPTION,
) -> None:
    """Expose physical handoff risks across footprints, pins/pads, sheets, and models."""
    project = resolve_root(root)
    with fail_on_error("audit project"):
        result = audit_project(project, level)
    grouped: dict[str, list[Diagnostic]] = defaultdict(list)
    for finding in result.findings:
        grouped[finding.code or "finding"].append(finding)
    for code, rows in grouped.items():
        status = ERROR if any(row.level == "error" for row in rows) else WARNING
        say(status, f"{code.replace('-', ' ')} ({len(rows)})")
        shown = rows if precise else rows[:8]
        for row in shown:
            console().print(f"  {escape(row.message)}")
        if len(rows) > len(shown):
            console().print(f"  [dim]{len(rows) - len(shown)} more; use --precise[/dim]")
    errors = sum(finding.level == "error" for finding in result.findings)
    if result.findings:
        counts = ((errors, "error"), (len(result.findings) - errors, "warning"))
        summary = ", ".join(counted(number, noun) for number, noun in counts if number)
        say(ERROR if errors else WARNING, summary)
    else:
        checked = f"{counted(result.symbols, 'placed part')} checked"
        if result.datasheet_parts:
            checked += f", {result.datasheet_parts} against a datasheet"
        say(DONE, f"audit clean; {checked}")
    emit(report.audit_data(project, result, level), ok=not errors)
    if errors:
        raise typer.Exit(code=1)


def verify(
    root: Path | None = typer.Argument(
        None,
        help="Root .kicad_sch or project directory; defaults to the project here.",
    ),
    level: Level = LEVEL_OPTION,
    as_json: bool = JSON_OPTION,
) -> None:
    """Prove that every used symbol, footprint, and 3D model travels or comes with KiCad."""
    project = resolve_root(root)
    result = verify_project(project, level)
    for diagnostic in result.diagnostics:
        say(ERROR if diagnostic.level == "error" else WARNING, diagnostic.message)
    if result.ok:
        say(DONE, _verified(result))
    emit(report.verify_data(project, result), ok=result.ok)
    if not result.ok:
        raise typer.Exit(code=1 if result.stopped is None else 2)


def _verified(result: VerificationReport) -> str:
    summary = (
        f"{counted(result.symbols, 'symbol')} from {counted(result.libraries, 'library')}, "
        f"{counted(result.footprints, 'footprint')} from "
        f"{counted(result.footprint_libraries, 'library')}, "
        f"{counted(result.model_files, 'custom 3D model')}"
    )
    if result.level is Level.SEALED:
        return f"source-complete; {summary}"
    if result.stock_release is None:
        return f"portable; {summary}"
    stock = counted(result.stock_libraries, "library")
    return f"portable; {summary}; {stock} from KiCad {result.stock_release} itself"


def register(app: typer.Typer) -> None:
    app.command()(scan)
    app.command()(audit)
    app.command()(verify)
