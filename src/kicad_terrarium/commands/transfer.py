"""The commands that find parts and copy them: list, pluck, and sprout."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import typer

from kicad_terrarium.commands.common import (
    DRY_RUN_OPTION,
    JSON_OPTION,
    carry_out,
    console,
    emit,
    fail,
    fail_on_error,
    full_home,
    load_user_config,
    path_from,
    project_name,
    resolve_root,
    say,
    short_path,
    show_backups,
    show_plan,
)
from kicad_terrarium.commands.findings import show_findings
from kicad_terrarium.commands.layout import Layout
from kicad_terrarium.commands.overview import Explained
from kicad_terrarium.commands.question import NAME_OPTION, ask_for_name, can_ask
from kicad_terrarium.core import report
from kicad_terrarium.core.companions import Companion, State
from kicad_terrarium.core.library import SymbolSource, choose_source, read_libraries
from kicad_terrarium.core.managed import own_prefix
from kicad_terrarium.core.model_files import model_format, model_name
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.project import find_projects
from kicad_terrarium.core.workflows import TransferResult, plan_pluck, plan_sprout
from kicad_terrarium.presentation import ATTENTION, GOOD, WARNING


def show_skipped(problems: list[Diagnostic]) -> None:
    """Say which libraries were left out, without mixing it into the results."""
    if problems:
        page = Layout(console(stderr=True))
        show_findings(page, problems)
        page.show()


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
        _list_projects(everything=everything)
    else:
        _list_symbols(target)


def _list_projects(*, everything: bool) -> None:
    config = load_user_config()
    missing = [folder for folder in config.project_roots if not folder.is_dir()]
    for folder in missing:
        say(WARNING, f"{short_path(folder)} isn't a folder", stderr=True)
    projects, copies = find_projects(
        config.project_roots, ignore=config.project_ignore, everything=everything
    )
    page = Layout(console())
    if projects:
        page.rows([(item.stem, short_path(item.parent)) for item in projects], value="dim")
    elif config.project_roots:
        page.text("There is no KiCad project in your project folders.")
    else:
        page.text(
            "kt doesn't know where your projects are yet. Run 'kt init' to choose the folders."
        )
    page.show()
    if copies:
        page = Layout(console(stderr=True))
        page.text(f"{copies} more in backup or ignored folders; --all shows them", "dim")
        page.show(framed=False)
    emit(report.projects_data(projects, copies, missing))


def _list_symbols(target: Path) -> None:
    problems: list[Diagnostic] = []
    with fail_on_error(f"inspect {target}"):
        catalog = list(read_libraries(full_home(target), problems))
    show_skipped(problems)
    if not catalog:
        fail(f"no readable symbol libraries found under {target}")
    page = Layout(console())
    for library, definitions in catalog:
        page.title(library.label, str(len(definitions)))
        for name in sorted(definitions):
            page.text(name, indent=2)
    page.show()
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
    name: str | None = NAME_OPTION,
    dry_run: bool = DRY_RUN_OPTION,
    as_json: bool = JSON_OPTION,
) -> None:
    """Copy a part into a project: its symbol, its footprint and its 3D model."""
    config = load_user_config()
    source_path = from_ or config.vault
    if source_path is None:
        fail("no source given and no vault configured; run 'kt init'")
    source = _choose_source(source_path, symbol, from_library)
    execute_pluck(source, resolve_root(into), name=name, dry_run=dry_run)


def _show_footprint(page: Layout, footprint: Companion) -> None:
    """Which footprint the symbol asks for, and whether it came along with its 3D models."""
    if footprint.state is State.KICADS:
        page.rows({"footprint": f"{footprint.name}, which comes with KiCad"})
    elif footprint.state is State.NONE:
        page.rows({"footprint": "none, because the symbol doesn't name one"}, value="dim")
    elif footprint.state is State.MISSING:
        words = f"{footprint.name} isn't here, so the symbol comes without it"
        page.rows({"footprint": words}, value=ATTENTION)
    else:
        name = footprint.name.partition(":")[2]
        page.rows({"footprint": f"{name}, as in the design" if footprint.is_from_design else name})
    if footprint.in_design and not footprint.is_from_design:
        page.rows({"your design": f"uses {footprint.in_design}"})
    if footprint.models:
        names = [model_name(path) + model_format(path) for path in footprint.models]
        page.rows({"3D model": ", ".join(dict.fromkeys(names))})
    for path in dict.fromkeys(footprint.kicad_models):
        page.rows({"3D model": f"{PurePosixPath(path).name}, which comes with KiCad"})
    for path in dict.fromkeys(footprint.missing_models):
        problem = "isn't here" if model_format(path) else "has a format that KiCad can't read"
        page.rows({"3D model": f"{path} {problem}"}, value=ATTENTION)


def _show_transfer(symbol: str, place: str, result: TransferResult, *, dry_run: bool) -> Layout:
    """Carry a copy out or only show it, and say what belongs to the part now."""
    page, changes = Layout(console()), result.plan.changes
    if not changes:
        page.headline(symbol, f"is in {place} already", GOOD)
    elif dry_run:
        page.headline(symbol, f"would go into {place}", ATTENTION)
    else:
        carry_out(result.plan)
        page.headline(symbol, f"is in {place} now", GOOD)
    page.rows({"library": path_from(result.folder, result.destination)})
    if result.footprints:
        _show_footprint(page, result.footprints[-1])
    if result.parents:
        page.rows({"with": f"{', '.join(result.parents)}, which it is derived from"})
    if dry_run and changes:
        page.gap()
        show_plan(page, changes, result.folder)
    return page


def execute_pluck(
    source: SymbolSource, root: Path, *, name: str | None = None, dry_run: bool = False
) -> None:
    """Copy a part into a project, once it is clear where it comes from."""
    with fail_on_error():
        result = plan_pluck(source, root, name)
        is_new = result.plan.changes and not own_prefix(root.parent)
        if is_new and name is None and not dry_run and can_ask():
            result = plan_pluck(source, root, ask_for_name(result.nickname))
    page = _show_transfer(source.symbol, project_name(root), result, dry_run=dry_run)
    if not dry_run:
        page.rows({"in KiCad": f"{result.nickname}:{source.symbol}"})
        if result.completed:
            page.rows({"on sheets": "kt seal gives placed copies of it the footprint as well"})
        page.gap()
        show_backups(page, result.plan.changes)
    page.show()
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
    dry_run: bool = DRY_RUN_OPTION,
    as_json: bool = JSON_OPTION,
) -> None:
    """Copy a part into your vault: its symbol, its footprint and its 3D model."""
    config = load_user_config()
    if config.vault is None:
        fail("no vault configured; run 'kt init'")
    source = _choose_source(from_ or resolve_root(None), symbol, from_library)
    execute_sprout(source, config.vault, library=library, dry_run=dry_run)


def execute_sprout(
    source: SymbolSource, vault: Path, *, library: str | None = None, dry_run: bool = False
) -> None:
    """Copy a part into the vault, once it is clear where it comes from."""
    with fail_on_error():
        result = plan_sprout(source, vault, library=library)
    page = _show_transfer(source.symbol, "your vault", result, dry_run=dry_run)
    if not dry_run:
        page.gap()
        show_backups(page, result.plan.changes)
    page.show()
    emit(report.transfer_data(source.symbol, result, dry_run=dry_run))


def register(app: typer.Typer) -> None:
    app.command("list", cls=Explained)(list_)
    app.command(cls=Explained)(pluck)
    app.command(cls=Explained)(sprout)
