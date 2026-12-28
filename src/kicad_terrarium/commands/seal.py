"""The command that brings every used part into the project."""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath

import typer

from kicad_terrarium.commands.common import (
    DRY_RUN_OPTION,
    JSON_OPTION,
    PROJECT_ARGUMENT,
    carry_out,
    console,
    emit,
    fail_on_error,
    on_project,
    path_from,
    project_name,
    resolve_root,
    runtime,
    saved_settings,
    short_path,
    show_backups,
)
from kicad_terrarium.commands.findings import (
    ONCE_THERE,
    WITHOUT_MODELS,
    by_name,
    in_a_row,
    only_lacks_models,
    show_findings,
    show_gone_sheets,
)
from kicad_terrarium.commands.garden import can_move, play, with_fern
from kicad_terrarium.commands.inspect import show_counts
from kicad_terrarium.commands.layout import INDENT, Layout
from kicad_terrarium.commands.overview import Explained
from kicad_terrarium.core import report
from kicad_terrarium.core.extract import symbol_definitions
from kicad_terrarium.core.footprints import is_stock_model_path
from kicad_terrarium.core.io import PlannedChange
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS, LibraryKind
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_DIRECTORY, USUAL_NAME, prefix_for
from kicad_terrarium.core.matching import listed
from kicad_terrarium.core.model_files import MODELS, model_name
from kicad_terrarium.core.models import DEFAULT_LEVEL, Diagnostic, Level
from kicad_terrarium.core.sources import LeftPart, SealedLibrary
from kicad_terrarium.core.tables import PROJECT_PREFIX
from kicad_terrarium.core.verify import VerificationReport, verify_project
from kicad_terrarium.core.workflows import SealResult, plan_seal
from kicad_terrarium.presentation import ATTENTION, GOOD, counted, detect_theme

_COPIES = TERRARIUM_LIBRARY_DIRECTORY.as_posix()
_GROWS, _BESIDE = 1.4, 24


def _joined(
    libraries: Iterable[SealedLibrary],
    row: Callable[[SealedLibrary], str],
    names: Callable[[SealedLibrary], Iterable[str]],
) -> dict[str, str]:
    """Some names of every library, for all libraries with the same row together."""
    found: dict[str, list[str]] = {}
    for library in libraries:
        found.setdefault(row(library), []).extend(names(library))
    return {name: in_a_row(all_names) for name, all_names in found.items() if all_names}


def _taken_from(kinds: Iterable[LibraryKind]) -> str:
    return f"taken from the project's own {' and '.join(kind.home for kind in kinds)}"


def _show_details(page: Layout, folder: Path, result: SealResult) -> None:
    """What somebody wouldn't expect from a plain copy."""
    libraries = result.libraries
    models: dict[str, list[str]] = {}
    for written, path in result.found_models.items():
        if written in result.downloaded_models:
            continue
        home = PurePosixPath(path.removeprefix(PROJECT_PREFIX)).parent
        place = "KiCad" if is_stock_model_path(path) else f"{home}/"
        models.setdefault(place, []).append(model_name(path))

    def kind(library: SealedLibrary) -> str:
        return library.kind.stock

    def name(library: SealedLibrary) -> str:
        return result.setup.original(library.nickname)

    def replaced(library: SealedLibrary) -> list[str]:
        different = {part.partition(":")[2] for part in library.different}
        return [name for name in library.replaced if name not in different]

    lost = dict.fromkeys(item.kind for item in libraries if item.recovered)
    different = dict.fromkeys(item.kind for item in libraries if item.different)
    loose = {name.partition(":")[2]: file for name, file in result.found_footprints.items()}
    inside = {name: file for name, file in loose.items() if file.is_relative_to(folder)}
    downloads = [file for name, file in loose.items() if name not in inside]
    named: dict[str, list[str]] = {}
    for full in result.named_footprints.values():
        library, _colon, footprint = full.partition(":")
        if footprint not in loose:
            named.setdefault(result.setup.original(library), []).append(footprint)
    for words, rows in (
        (
            "footprints that didn't say which library they are from",
            {library: in_a_row(names) for library, names in named.items()},
        ),
        (
            "footprints in no library, but in a folder of the project",
            {name: path_from(folder, file) for name, file in inside.items()},
        ),
        (
            "found only in Downloads",
            {
                file.name: short_path(file.parent)
                for file in (*downloads, *result.downloaded_models.values())
            },
        ),
        (
            f"in no library here, so {_taken_from(lost)}",
            _joined(libraries, kind, lambda item: item.recovered),
        ),
        (
            f"with other {listed([word for item in different for word in item.contacts])} than "
            f"in KiCad's library, so {_taken_from(different)}",
            _joined(libraries, kind, lambda item: item.different),
        ),
        (
            "changed in KiCad's own library here, so others have different ones",
            _joined(libraries, name, lambda item: item.edited),
        ),
        ("no longer used, so removed", _joined(libraries, name, lambda item: item.removed)),
        (
            "replaced by what the library has now",
            _joined(libraries, name, replaced),
        ),
        (
            "in no library table until now",
            {
                name(item): path_from(folder, item.registered)
                for item in libraries
                if item.registered
            },
        ),
        (
            "3D models found by their names, because their paths lead nowhere",
            {place: in_a_row(names) for place, names in models.items()},
        ),
    ):
        if rows:
            page.title(words)
            page.rows(rows, indent=INDENT)


def _contents(changes: Sequence[PlannedChange]) -> str:
    """How many parts some new files bring."""
    suffix = changes[0].path.suffix
    if suffix == ".kicad_sym":
        texts = ((change.content or b"").decode() for change in changes)
        return counted(sum(len(symbol_definitions(text)) for text in texts), "symbol")
    if suffix == ".kicad_mod":
        return counted(len(changes), "footprint")
    return counted(len(changes), "3D model")


def _show_new_files(page: Layout, changes: Iterable[PlannedChange], folder: Path) -> None:
    """The new files as a short tree, with one line for all footprints or models of a library."""
    copies = folder / _COPIES
    inside: dict[tuple[bool, str], list[PlannedChange]] = {}
    beside: list[str] = []
    for change in changes:
        if change.path.is_relative_to(copies):
            path = change.path.relative_to(copies)
            together = path.suffix != ".kicad_sym"
            name = f"{path.parent.as_posix()}/" if together else path.as_posix()
            inside.setdefault((together, name), []).append(change)
        else:
            beside.append(path_from(folder, change.path))
    if inside:
        page.title(f"{_COPIES}/")
        ordered = sorted(inside, key=lambda key: (key[0], by_name(key[1])))
        rows = {key[1]: _contents(inside[key]) for key in ordered}
        page.rows(rows, value="dim", indent=INDENT)
    if beside:
        page.title("new in the project's folder")
        page.text(in_a_row(beside, None), indent=INDENT)


def _left(result: SealResult) -> dict[LibraryKind, Mapping[str, LeftPart]]:
    return {SYMBOLS: result.left_symbols, FOOTPRINTS: result.left_footprints}


def _show_left(page: Layout, result: SealResult, level: str = "") -> None:
    """The parts that keep their names, by the reason why kt can't copy them."""
    for kind, all_left in _left(result).items():
        reasons: dict[str, dict[str, str]] = {}
        for name, left in all_left.items():
            parts = in_a_row(left.parts) or "on the board"
            reasons.setdefault(left.reason, {})[name] = parts
        if reasons:
            page.title(f"{kind.part}s that kt can't copy, so they stay as they are", level)
        for reason, names in reasons.items():
            page.rows(names, indent=INDENT)
            page.text(reason, "dim", INDENT)
        if any(not reason.endswith("again") for reason in reasons):
            another = f"another {kind.part}{' or none' if kind is FOOTPRINTS else ''}"
            page.text(f"In KiCad, give these parts {another}, and seal again.", "", INDENT)


def _is_about(finding: Diagnostic, left: Mapping[LibraryKind, Iterable[str]]) -> bool:
    """Whether `verify` found the same as `seal`, which knows more about the reason."""
    for kind, names in left.items():
        ids = [name.partition(":") for name in names]
        parts = {(library, name) for library, _colon, name in ids}
        is_the_part = (
            finding.code == f"missing-{kind.part}" and (finding.row, finding.name) in parts
        )
        if is_the_part or (
            finding.row == kind.stock and finding.name in {library for library, *_ in ids}
        ):
            return True
    return finding.code == "invalid-footprint-id"


def _once_there(result: SealResult) -> str:
    """When the next seal links the lost 3D models, and what still keeps it from that."""
    closed = " kt isn't allowed to read Downloads at the moment." if result.closed_downloads else ""
    return f"{ONCE_THERE}.{closed}"


def _show_preview(page: Layout, project: Path, result: SealResult) -> None:
    """What would change, and where everything comes from."""
    changes, folder = result.plan.changes, project.parent
    new = [change for change in changes if change.expected_digest is None]
    if new:
        page.headline(
            project_name(project), f"would get {counted(len(new), 'new file')}", ATTENTION
        )
    else:
        page.headline(project_name(project), "would change" if changes else "stays as it is")
    _show_new_files(page, new, folder)
    for words, kind in (
        ("changed, with a .bak beside each", "write"),
        ("removed, with a .bak in their place", "delete"),
    ):
        old = [change for change in changes if change not in new and change.kind == kind]
        if old:
            page.title(words)
            page.text(
                in_a_row((path_from(folder, change.path) for change in old), None), indent=INDENT
            )
    origins = {
        result.setup.original(item.nickname): ", ".join(
            short_path(path.parent) for path in item.copied_from
        )
        for item in result.libraries
        if item.copied_from
    }
    if origins:
        page.title("copied from")
        rows = {name: origins[name] for name in sorted(origins, key=by_name)}
        page.rows(rows, value="dim", indent=INDENT)
        settings, version = result.setup.settings, result.setup.version
        if settings is not None:
            where = short_path(settings)
            page.text(f"kt read the settings of KiCad {version} in {where}.", "dim", INDENT)
    dropped = [name for library in result.libraries for name in library.dropped]
    if dropped:
        page.title("no longer in the library table")
        page.text(in_a_row(dropped), indent=INDENT)
        page.text("They lead out of the project.", "dim", INDENT)
    if result.missing_sheets:
        page.title("sheets that don't exist, so their parts stay as they are", "warning")
        for sheet in result.missing_sheets:
            page.text(sheet, indent=INDENT)
    _show_left(page, result, "warning")
    waiting = result.undownloaded_models
    if waiting:
        page.title("3D models that are still in Git LFS, so run 'git lfs pull' first", "warning")
        page.text(in_a_row(map(model_name, waiting)), indent=INDENT)
    if lost := [model for model in result.missing_models if model not in waiting]:
        page.title("3D models that can't be found or read, so their paths stay", "warning")
        for model in lost:
            page.text(model, indent=INDENT)
        page.text(f"kt seal links them {_once_there(result)}", "dim", INDENT)


def _show_copied(page: Layout, result: SealResult, title: str = "") -> None:
    """How many parts were copied, and from which libraries."""
    counts: Counter[str] = Counter()
    sources: dict[str, list[str]] = {}
    for library in result.libraries:
        if library.copied:
            counts[library.kind.stock] += library.copied
            names = map(result.setup.original, library.sources)
            sources.setdefault(library.kind.stock, []).extend(names)
    rows = {kind: f"{counts[kind]:<4}from {in_a_row(names)}" for kind, names in sources.items()}
    if result.changed_model_files:
        rows[MODELS] = str(result.changed_model_files)
    if rows and title:
        page.title(title)
    page.rows(rows)


def _still_waiting(
    project: Path, result: SealResult, found: Sequence[Diagnostic]
) -> list[Diagnostic]:
    """The models that kt couldn't copy yet, although others would find them where they are."""
    told = {finding.name for finding in found}
    return [
        Diagnostic(
            "error",
            f"3D model {path} can't be copied yet",
            project,
            "undownloaded-model",
            MODELS,
            name,
        )
        for path in result.undownloaded_models
        if (name := model_name(path)) not in told
    ]


def _show_outcome(
    page: Layout,
    project: Path,
    result: SealResult,
    found: VerificationReport,
    left: Sequence[Diagnostic],
) -> None:
    """What was copied, or what is still missing because kt can't help there."""
    changes = result.plan.changes
    if left:
        lacks = only_lacks_models(left)
        what = f"only lacks {lacks}" if lacks else "isn't complete yet"
        page.headline(project_name(project), what, ATTENTION)
        others = [finding for finding in left if not _is_about(finding, _left(result))]
        show_findings(page, others, parts_first=False)
        _show_left(page, result)
        page.gap()
        page.text(WITHOUT_MODELS if lacks else "kt seal can't fix this.", "dim")
        if any(finding.code == "missing-model" for finding in left):
            links = "kt seal links them" if lacks else "It links 3D models"
            page.text(f"{links} {_once_there(result)}", "dim")
    else:
        page.headline(project_name(project), "is complete" + ("" if changes else " already"), GOOD)
    if changes:
        _show_copied(page, result, "copied into the project" if left else "")
    elif not left:
        show_counts(page, found)
        return
    _show_details(page, project.parent, result)
    page.gap()
    if any(change.path.is_relative_to(project.parent / _COPIES) for change in changes):
        page.text(f"The copies are in {_COPIES}.", "dim")
        page.text(f"In KiCad, their libraries begin with {result.setup.prefix}.", "dim")
    show_backups(page, changes)
    names = {name for found in result.left_out.values() for name in found}
    if names and changes:
        page.text(f"{counted(len(names), 'more library')} come with KiCad.", "dim")


def _celebrate(page: Layout) -> None:
    """The result with a fern that grows beside it, because the project is complete now."""
    settings, console = saved_settings(), page.console
    theme = detect_theme(runtime.theme or settings.theme, console)
    if not settings.fern or not can_move(console):
        page.show()
        return
    lines = page.framed()
    columns = max(line.cell_len for line in lines) + _BESIDE
    picture = with_fern(lines, min(columns, console.width - 1), theme, 1 / _GROWS)
    if picture is None:
        page.show()
    else:
        play(console, picture, _GROWS)


def _is_first(result: SealResult) -> bool:
    """Whether the project gets its first copies, so that somebody has to give them a name."""
    copies = (item.nickname.startswith(result.setup.prefix) for item in result.libraries)
    return not result.setup.own_prefix and any(copies)


def _can_ask() -> bool:
    """Whether a person is at the other end, and not a script, a pipe or an agent."""
    return runtime.json_command is None and sys.stdin.isatty() and sys.stdout.isatty()


def _checked_name(name: str) -> str:
    """What somebody typed, or the reason why it can't be a name, and then kt asks again."""
    try:
        prefix_for(name)
    except ValueError as error:
        raise typer.BadParameter(str(error)) from error
    return name


def _ask_for_name(result: SealResult) -> str:
    """What the project's own libraries should be called. Enter takes the usual name."""
    copies = [item for item in result.libraries if item.nickname.startswith(result.setup.prefix)]
    first = min((item.nickname for item in copies), key=by_name)
    page = Layout(console())
    page.headline("What should the project's own libraries be called in KiCad?", "")
    page.text(
        f"With {USUAL_NAME}, the copy of {result.setup.original(first)} is called {first}. You "
        "choose this once for each project.",
        "dim",
    )
    page.show()
    return str(typer.prompt("  Name", USUAL_NAME, value_proc=_checked_name))


def seal(
    root: Path | None = PROJECT_ARGUMENT,
    level: Level = typer.Option(
        DEFAULT_LEVEL,
        "--level",
        help="portable: copy what KiCad itself doesn't ship. sealed: copy every used part.",
    ),
    name: str | None = typer.Option(
        None,
        "--name",
        help="What the copied libraries begin with in KiCad: NAME__Sensors. The first seal of a "
        f"project decides that.  [default: {USUAL_NAME}]",
        show_default=False,
    ),
    dry_run: bool = DRY_RUN_OPTION,
    as_json: bool = JSON_OPTION,
) -> None:
    """Copy used symbols, footprints, and 3D models that others don't have into the project."""
    project = resolve_root(root)
    with fail_on_error():
        result = plan_seal(project, level, name or "")
        if name is None and not dry_run and _is_first(result) and _can_ask():
            chosen = _ask_for_name(result)
            result = plan_seal(project, level, chosen) if chosen != USUAL_NAME else result
    page, left = Layout(console()), []
    if dry_run:
        _show_preview(page, project, result)
        _show_details(page, project.parent, result)
    else:
        carry_out(result.plan)
        found = verify_project(project, level)
        left = [item for item in found.diagnostics if item.level == "error"]
        left += _still_waiting(project, result, left)
        _show_outcome(page, project, result, found, left)
    show_gone_sheets(page, result.gone_sheets)
    if result.setup.notes and any(item.copied_from for item in result.libraries):
        page.title("about KiCad on this computer", "warning")
        for note in result.setup.notes:
            page.text(note)
    if dry_run:
        page.gap()
        page.text("Nothing is written yet.", "dim")
        lost = counted(len(result.missing_models), "3D model")
        still = f", but {lost} will still be missing" if result.missing_models else ""
        written = {on_project("kt seal", root, level): f"writes it{still}"}
        page.steps(written if result.plan.changes else {})
    if result.plan.changes and not dry_run and not left:
        _celebrate(page)
    else:
        page.show()
    emit(report.seal_data(project, result, left, dry_run=dry_run), ok=not left)
    if left:
        raise typer.Exit(code=1)


def register(app: typer.Typer) -> None:
    app.command(cls=Explained)(seal)
