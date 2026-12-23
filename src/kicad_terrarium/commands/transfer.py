"""Library discovery, symbol transfer, and project finalization commands."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.markup import escape

from kicad_terrarium.commands.common import (
    JSON_OPTION,
    apply_plan,
    console,
    emit,
    fail,
    fail_on_error,
    full_home,
    load_user_config,
    resolve_root,
    say,
    short_path,
)
from kicad_terrarium.core import report
from kicad_terrarium.core.kicad import KicadSetup
from kicad_terrarium.core.library import SymbolSource, choose_source, read_libraries
from kicad_terrarium.core.models import DEFAULT_LEVEL, Diagnostic, Level
from kicad_terrarium.core.project import find_projects
from kicad_terrarium.core.sources import SealedLibrary
from kicad_terrarium.core.verify import verify_project
from kicad_terrarium.core.workflows import plan_pluck, plan_seal, plan_sprout
from kicad_terrarium.presentation import DONE, UNCHANGED, WARNING, counted, outcome

_MOST_NAMES = 8


def show_skipped(problems: list[Diagnostic]) -> None:
    """Say which libraries were left out, without mixing it into the results."""
    for problem in problems:
        say(WARNING, problem.message, stderr=True)


def _choose_source(source: Path, symbol: str, library: str | None) -> SymbolSource:
    problems: list[Diagnostic] = []
    try:
        found = choose_source(full_home(source), symbol, library, problems)
    except (OSError, ValueError) as error:
        show_skipped(problems)
        hint = "; use --from-library" if "ambiguous" in str(error) else ""
        fail(f"{error}{hint}")
    show_skipped(problems)
    return found


def list_(
    target: Path | None = typer.Argument(
        None,
        help="A library, vault, or project to look into. Without it, kt lists your projects.",
    ),
    everything: bool = typer.Option(
        False, "--all", help="Include projects in backup folders and ignored folders."
    ),
    as_json: bool = JSON_OPTION,
) -> None:
    """List projects, libraries, or symbols without opening KiCad."""
    if target is None:
        config = load_user_config()
        missing = [folder for folder in config.project_roots if not folder.is_dir()]
        for folder in missing:
            say(WARNING, f"{short_path(folder)} isn't a folder", stderr=True)
        projects, copies = find_projects(
            config.project_roots, ignore=config.project_ignore, everything=everything
        )
        if not config.project_roots:
            say(UNCHANGED, "kt doesn't know your project folders yet; run 'kt init'")
        elif not projects:
            say(UNCHANGED, "no projects found in configured roots")
        for project in projects:
            console().print(
                f"  {escape(project.stem)}  [dim]{escape(short_path(project.parent))}[/dim]"
            )
        if copies:
            console(stderr=True).print(
                f"[dim]{copies} more in backup or ignored folders; use --all[/dim]"
            )
        emit(report.projects_data(projects, copies, missing))
        return

    problems: list[Diagnostic] = []
    with fail_on_error(f"inspect {target}"):
        catalog = list(read_libraries(full_home(target), problems))
    show_skipped(problems)
    if not catalog:
        fail(f"no readable symbol libraries found under {target}")
    for library, definitions in catalog:
        console().print(f"[bold]{escape(library.label)}[/bold]  {len(definitions)}")
        for name in sorted(definitions):
            console().print(f"  {escape(name)}")
    emit(report.libraries_data(full_home(target), catalog, problems))


def pluck(
    symbol: str = typer.Argument(..., help="The symbol's name."),
    from_: Path | None = typer.Option(
        None,
        "--from",
        help="Where it is: a library, a vault, or a project; defaults to your vault.",
    ),
    from_library: str | None = typer.Option(
        None,
        "--from-library",
        help="Which library, if several have it, for example sensors/environmental.",
    ),
    into: Path | None = typer.Option(
        None,
        "--into",
        help="The project to copy it into; defaults to the project here.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the exact plan; write nothing."),
    as_json: bool = JSON_OPTION,
) -> None:
    """Copy a symbol, and those it is derived from, into a project."""
    config = load_user_config()
    source_path = from_ or config.vault
    if source_path is None:
        fail("no source given and no vault configured; run 'kt init'")
    source = _choose_source(source_path, symbol, from_library)
    execute_pluck(source, resolve_root(into), dry_run=dry_run)


def execute_pluck(source: SymbolSource, root: Path, *, dry_run: bool = False) -> None:
    """Copy a symbol into a project, once it is clear where it comes from."""
    with fail_on_error():
        result = plan_pluck(source, root)
    apply_plan(result.plan, dry_run=dry_run)
    parents = f" with {', '.join(result.parents)}" if result.parents else ""
    say(
        outcome(result.plan.changes, dry_run=dry_run),
        f"plucked {source.symbol}{parents} into {short_path(result.destination)}",
    )
    if not dry_run:
        console().print(
            f"[dim]place it in KiCad as {escape(result.nickname)}:{escape(source.symbol)}[/dim]"
        )
    emit(report.transfer_data(source.symbol, result, dry_run=dry_run))


def sprout(
    symbol: str = typer.Argument(..., help="The symbol's name."),
    from_: Path | None = typer.Option(
        None,
        "--from",
        help="Where it is: a library or a project; defaults to the project here.",
    ),
    from_library: str | None = typer.Option(
        None,
        "--from-library",
        help="Which library, if several have it, for example sensors/environmental.",
    ),
    library: str | None = typer.Option(
        None,
        "--library",
        help="Which library of the vault gets it, for example sensors/environmental.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the exact plan; write nothing."),
    as_json: bool = JSON_OPTION,
) -> None:
    """Copy a project's symbol into your vault."""
    config = load_user_config()
    if config.vault is None:
        fail("no vault configured; run 'kt init'")
    source = _choose_source(from_ or resolve_root(None), symbol, from_library)
    execute_sprout(source, config.vault, library=library, dry_run=dry_run)


def execute_sprout(
    source: SymbolSource, vault: Path, *, library: str | None = None, dry_run: bool = False
) -> None:
    """Copy a symbol into the vault, once it is clear where it comes from."""
    with fail_on_error():
        result = plan_sprout(source, vault, library=library)
    apply_plan(result.plan, dry_run=dry_run)
    say(
        outcome(result.plan.changes, dry_run=dry_run),
        f"sprouted {source.symbol} into {short_path(result.destination)}",
    )
    emit(report.transfer_data(source.symbol, result, dry_run=dry_run))


def _print_sealed_library(library: SealedLibrary, *, dry_run: bool) -> None:
    """One library's line, then every part its project copy loses or gets anew."""
    migrated = [source for source in library.sources if source != library.nickname]
    label = f"{', '.join(migrated)} -> {library.nickname}" if migrated else library.nickname
    say(
        outcome(library.changed, dry_run=dry_run),
        f"{label}: {counted(library.used, library.kind.part)} used, {library.kept} kept",
    )
    for origin in library.origins:
        console().print(f"  [dim]from {escape(short_path(origin))}[/dim]")
    if library.dropped:
        rows = escape(" and ".join(library.dropped))
        leads = "it leads" if len(library.dropped) == 1 else "they lead"
        console().print(f"  removes {rows} from the project's table: {leads} out of the project")
    if library.edited:
        edited = escape(", ".join(library.edited))
        console().print(
            f"  changed there, so others have different {library.kind.contacts}: {edited}"
        )
    if library.registered is not None:
        console().print(
            f"  registers {escape(short_path(library.registered))}, which no library table listed"
        )
    for action, names in (("removes", library.removed), ("replaces", library.replaced)):
        if names:
            console().print(f"  {action} {len(names)}: {escape(', '.join(names))}")


def _print_recovered(libraries: list[SealedLibrary], *, dry_run: bool) -> None:
    """The parts that only the project's own sheets and board still had."""
    parts = [part for library in libraries for part in library.recovered]
    if not parts:
        return
    homes = dict.fromkeys(library.kind.home for library in libraries if library.recovered)
    verbs = ("is", "it comes") if len(parts) == 1 else ("are", "they come")
    more = len(parts) - _MOST_NAMES
    names = ", ".join(parts[:_MOST_NAMES]) + (f", and {more} more" if more > 0 else "")
    say(
        outcome(True, dry_run=dry_run),
        f"{counted(len(parts), 'part')} {verbs[0]} in no library here, so {verbs[1]} from the "
        f"project's own {' and '.join(homes)}: {names}",
    )


def seal(
    root: Path | None = typer.Argument(
        None,
        help="The project's folder or its top .kicad_sch; defaults to the project here.",
    ),
    level: Level = typer.Option(
        DEFAULT_LEVEL,
        "--level",
        help="portable: copy what KiCad itself doesn't ship. sealed: copy every used part.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the exact plan; write nothing."),
    as_json: bool = JSON_OPTION,
) -> None:
    """Copy used symbols, footprints, and 3D models that others don't have into the project."""
    project = resolve_root(root)
    with fail_on_error():
        result = plan_seal(project, level)
    if any(library.origins or library.recovered for library in result.libraries):
        _print_setup(result.setup)
    apply_plan(result.plan, dry_run=dry_run)
    for library in result.libraries:
        _print_sealed_library(library, dry_run=dry_run)
    _print_recovered(result.libraries, dry_run=dry_run)
    if result.model_files:
        say(
            outcome(result.changed_model_files, dry_run=dry_run),
            f"{counted(result.model_files, 'custom 3D model')} inside the project",
        )
    if dry_run and result.missing_models:
        missing = counted(len(result.missing_models), "3D model")
        say(WARNING, f"{missing} can't be found, so the paths stay as they are")
        for model in result.missing_models:
            console().print(f"  {escape(model)}")
    left_out = sorted({name for names in result.left_out.values() for name in names})
    if left_out:
        say(UNCHANGED, f"left out {counted(len(left_out), 'library')} of KiCad itself")
        console().print(f"  [dim]{escape(', '.join(left_out))}[/dim]")
    left = [] if dry_run else _report_what_is_left(project, level)
    if not (result.libraries or result.model_files or left_out):
        say(UNCHANGED, "project uses no external library definitions")
    elif not dry_run and not left:
        say(DONE if result.plan.changes else UNCHANGED, f"project sources are {level.value}")
    emit(report.seal_data(project, result, left, dry_run=dry_run), ok=not left)
    if left:
        raise typer.Exit(code=1)


def _print_setup(setup: KicadSetup) -> None:
    """Which KiCad the copied parts come from, and anything odd about it."""
    settings = short_path(setup.settings) if setup.settings is not None else "no settings"
    console().print(f"[dim]libraries of KiCad {setup.version} ({escape(settings)})[/dim]")
    for note in setup.notes:
        say(WARNING, note)


def _report_what_is_left(project: Path, level: Level) -> list[Diagnostic]:
    """Say so when the project still isn't complete, because seal can't repair everything."""
    errors = [item for item in verify_project(project, level).diagnostics if item.level == "error"]
    if not errors:
        return []
    say(WARNING, f"seal can't fix {counted(len(errors), 'remaining problem')}; see kt verify")
    for item in errors[:8]:
        console().print(f"  {escape(item.message)}")
    return errors


def register(app: typer.Typer) -> None:
    app.command("list")(list_)
    app.command()(pluck)
    app.command()(sprout)
    app.command()(seal)
