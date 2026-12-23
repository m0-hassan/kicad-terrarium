"""Complete, preflighted plans for every mutating Terrarium workflow."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from kicad_terrarium.core.discover import reassign_footprints
from kicad_terrarium.core.extract import SymbolDefinition, merge_symbols, pluck_symbols
from kicad_terrarium.core.formats import kicad_for_schematic
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import KicadSetup, find_setup
from kicad_terrarium.core.kinds import SYMBOLS
from kicad_terrarium.core.library import (
    LibrarySource,
    SymbolSource,
    discover_libraries,
    source_definitions,
)
from kicad_terrarium.core.managed import (
    TERRARIUM_LIBRARY_DIRECTORY,
    managed_description,
    terrarium_library_nickname,
)
from kicad_terrarium.core.models import DEFAULT_LEVEL, Level, PlacedSymbol
from kicad_terrarium.core.portable import existing_spelling
from kicad_terrarium.core.project import (
    ProjectRoot,
    locate_root,
    project_file_of,
    project_schematics,
    projects_sharing_folder,
    require_own_root,
)
from kicad_terrarium.core.seal_footprints import FootprintSeal
from kicad_terrarium.core.seal_symbols import SymbolSeal, refuse_unsupported, used_symbols
from kicad_terrarium.core.sizing import Rules, choose_footprint
from kicad_terrarium.core.sources import (
    SealedLibrary,
    SourceTables,
    project_uri,
    refuse_shared_change,
)
from kicad_terrarium.core.sources import WorkflowError as WorkflowError
from kicad_terrarium.core.stock import StockKind, StockLibraries, stock_libraries
from kicad_terrarium.core.tables import NewRow, set_rows, validate_library_nickname


@dataclass(frozen=True)
class TransferResult:
    """``folder`` is the project or the vault that the symbol goes into."""

    nickname: str
    folder: Path
    destination: Path
    parents: list[str]
    plan: OperationPlan


@dataclass(frozen=True)
class SealResult:
    plan: OperationPlan
    setup: KicadSetup
    level: Level
    libraries: list[SealedLibrary]
    left_out: Mapping[StockKind, Sequence[str]]
    model_files: int
    changed_model_files: int
    missing_models: tuple[str, ...]


@dataclass(frozen=True)
class FitResult:
    plan: OperationPlan
    applied: list[tuple[str, str]]
    skipped: dict[str, list[PlacedSymbol]]


def _open_project(root: Path) -> tuple[ProjectRoot, OperationPlan]:
    """A project kt may change, and an empty plan limited to its folder."""
    sheet = locate_root(root)
    project_file = project_file_of(sheet)
    plan = OperationPlan(sheet.parent, protected_projects=(sheet, project_file))
    plan.guard(project_file)
    return require_own_root(sheet), plan


def _read_sheets(project: ProjectRoot, plan: OperationPlan) -> dict[Path, str]:
    """Every reachable sheet, each remembered as an input of the plan."""
    sheets = project_schematics(project.sheet, plan.read_text)
    return {sheet: plan.read_text(sheet) for sheet in sheets}


def _symbol_additions(source: SymbolSource) -> dict[str, SymbolDefinition]:
    """The chosen symbol and its parents, ready to copy into another library."""
    additions, missing = pluck_symbols(source_definitions(source.library), {source.symbol})
    if missing:
        raise WorkflowError(f"source is missing symbol definitions or parents: {sorted(missing)}")
    refuse_unsupported(additions, "copy")
    return additions


def plan_pluck(source: SymbolSource, root: Path) -> TransferResult:
    """Plan an unambiguous symbol transfer into a self-contained project."""
    project, plan = _open_project(root)
    project_dir = project.sheet.parent
    for file in source.library.files:
        plan.guard(file)
    nickname = terrarium_library_nickname(source.library.nickname, source.library.group)
    destination = (project_dir / TERRARIUM_LIBRARY_DIRECTORY).joinpath(
        *source.library.group,
        f"{source.library.nickname}.kicad_sym",
    )
    tables = SourceTables(SYMBOLS, find_setup(project.sheet), plan)
    claimed, _entry = tables.claim(nickname, destination)
    destination = existing_spelling(project_dir, destination)
    if claimed.resolve() != destination.resolve():
        raise WorkflowError(
            f"{nickname!r} already points at a different project-local library: {claimed}"
        )

    additions = _symbol_additions(source)
    existing = plan.read_text(destination) if destination.is_file() else None
    output = merge_symbols(existing, additions, destination)
    if output != existing:
        if destination in tables.unregistered:
            raise WorkflowError(tables.unregistered[destination])
        refuse_shared_change(destination, tables.other_users(destination, ignoring={nickname}))

    table = project_dir / SYMBOLS.table_name
    table_text = plan.read_text(table) if table.is_file() else None
    row = NewRow(
        project_uri(project_dir, destination),
        managed_description("workbench", [source.library.selector]),
    )
    plan.write(destination, output, f"add {source.symbol} to {nickname}")
    plan.write(table, set_rows(table_text, table.name, {nickname: row}), f"register {nickname}")
    parents = sorted(additions.keys() - {source.symbol})
    return TransferResult(nickname, project_dir, destination, parents, plan)


def _library_in_vault(source: LibrarySource, vault: Path) -> str:
    """The vault library that takes a symbol from this one: its namesake, at any depth.

    Of several, the one that the source came from has the same folders. A new library is
    created at the top.
    """
    if not vault.is_dir():
        return source.nickname
    namesakes = [
        library
        for library in discover_libraries(vault, problems=[])
        if library.nickname == source.nickname
    ]
    origins = [item for item in namesakes if f"/{source.selector}".endswith(f"/{item.selector}")]
    if origins:
        return max(origins, key=lambda item: len(item.group)).selector
    if len(namesakes) > 1:
        raise WorkflowError(
            f"the vault has several libraries called {source.nickname}: "
            f"{', '.join(item.selector for item in namesakes)}; choose one with --library"
        )
    return namesakes[0].selector if namesakes else source.nickname


def _safe_vault_destination(vault: Path, library: str | None, fallback: str) -> tuple[Path, str]:
    """The one packed file a sprouted symbol goes into, and its library name."""
    if vault.suffix == ".kicad_symdir":
        raise WorkflowError(
            f"{vault.name} is an unpacked library, which kt can read but not add to; "
            "use a .kicad_sym file or an ordinary folder as the vault"
        )
    if vault.is_file() and vault.suffix != ".kicad_sym":
        raise WorkflowError(f"file vault must end in .kicad_sym: {vault}")
    if vault.is_file() or (not vault.exists() and vault.suffix == ".kicad_sym"):
        nickname = validate_library_nickname(vault.stem)
        if library is not None and library != nickname:
            raise WorkflowError(
                f"file vault has one library named {nickname!r}; --library cannot change it"
            )
        return vault.resolve(), nickname
    parts = Path(library or fallback).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise WorkflowError("vault sub-library path is invalid")
    for part in parts:
        validate_library_nickname(part)
        if part.casefold().endswith(".kicad_symdir"):
            raise WorkflowError(f"{part} is an unpacked library, which kt can't add to")
    nickname = parts[-1]
    destination = vault.joinpath(*parts[:-1], f"{nickname}.kicad_sym")
    selector = "/".join(parts)
    for existing in discover_libraries(vault, problems=[]):
        if existing.selector.casefold() != selector.casefold():
            continue
        if existing.unpacked:
            raise WorkflowError(
                f"the vault already has {existing.selector} as an unpacked library, which kt "
                "can't add to; choose another name with --library"
            )
        if existing.selector != selector:
            raise WorkflowError(
                f"the vault already has a library called {existing.selector}; add "
                f"--library {existing.selector} to use it, or choose another name"
            )
    return destination, nickname


def plan_sprout(
    source: SymbolSource,
    vault: Path,
    *,
    library: str | None = None,
) -> TransferResult:
    """Plan a symbol transfer into a file vault or nested library folder."""
    home = source.library.nickname if library else _library_in_vault(source.library, vault)
    destination, nickname = _safe_vault_destination(vault, library, home)
    folder = destination.parent if vault.suffix == ".kicad_sym" else vault
    plan = OperationPlan(folder)
    for file in source.library.files:
        plan.guard(file)
    additions = _symbol_additions(source)
    existing = plan.read_text(destination) if destination.is_file() else None
    output = merge_symbols(existing, additions, destination)
    plan.write(destination, output, f"sprout {source.symbol} into {nickname}")
    parents = sorted(additions.keys() - {source.symbol})
    return TransferResult(nickname, folder.resolve(), destination, parents, plan)


def _refuse_shared_folder(project: ProjectRoot, plan: OperationPlan) -> None:
    plan.list_folder(project.sheet.parent, "*.kicad_pro")
    others = projects_sharing_folder(project.project_file)
    if others:
        raise WorkflowError(
            f"{project.project_file.name} shares its folder and library tables with "
            f"{', '.join(path.name for path in others)}, so sealing one could remove parts the "
            "other uses; give each project its own folder first"
        )


def _parts_of_kicad(sheets: Mapping[Path, str]) -> StockLibraries:
    """What the KiCad version that this project needs ships itself."""
    kicad = 0
    for sheet, text in sheets.items():
        try:
            kicad = max(kicad, kicad_for_schematic(text))
        except ValueError as error:
            raise WorkflowError(f"cannot seal {sheet.name}: {error}") from error
    stock = stock_libraries(kicad)
    if stock is None:
        raise WorkflowError(
            f"this version of kt has no list of the libraries that come with KiCad {kicad}, so it "
            "can't leave them out; add --level sealed to copy every used part"
        )
    return stock


def plan_seal(root: Path, level: Level = DEFAULT_LEVEL) -> SealResult:
    """Copy the parts that others don't have into the project, under names of its own.

    ``PORTABLE`` leaves out what KiCad itself ships, as ``verify_project`` accepts it.

    First come the symbols and then the footprints, each with their libraries and what refers
    to them. The sheets refer to both, so they are written at the end.
    """
    project, plan = _open_project(root)
    _refuse_shared_folder(project, plan)
    sheets = _read_sheets(project, plan)
    wanted = used_symbols(sheets)
    setup = find_setup(project.sheet)
    stock = _parts_of_kicad(sheets) if level is Level.PORTABLE else None

    symbols = SymbolSeal(sheets, wanted, plan, setup, stock)
    libraries = symbols.write_libraries()
    symbols.write_table()
    sheets = symbols.repointed_sheets()

    footprints = FootprintSeal(project.sheet, sheets, plan, setup, stock)
    libraries += footprints.write_libraries()
    sheets = footprints.repointed_sheets()
    footprints.write_board()
    footprints.write_rules()
    footprints.write_table()
    changed_model_files = footprints.models.write()

    for sheet, text in sheets.items():
        plan.write(sheet, text, "use the copied parts")
    return SealResult(
        plan,
        setup,
        level,
        libraries,
        {"symbols": symbols.sources.left_out, "footprints": footprints.sources.left_out},
        len(footprints.models.inside),
        changed_model_files,
        tuple(sorted(footprints.models.missing)),
    )


def plan_fit(root: Path, rules: Rules) -> FitResult:
    project, plan = _open_project(root)
    applied: list[tuple[str, str]] = []
    skipped: dict[str, list[PlacedSymbol]] = {}

    def decide(item: PlacedSymbol) -> str | None:
        if item.footprint or not item.on_board or item.dnp:
            return None
        choice = choose_footprint(item.symbol_id, item.value, rules)
        if choice.reason is not None:
            skipped.setdefault(choice.reason, []).append(item)
        return choice.footprint

    for sheet, text in _read_sheets(project, plan).items():
        output, changed = reassign_footprints(text, decide)
        if changed:
            plan.write(sheet, output, f"apply fit profile {rules.name}")
            applied += changed
    return FitResult(plan, applied, skipped)
