"""Complete, preflighted plans for every mutating Terrarium workflow."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from kicad_terrarium.core.companions import Companion, Companions, FootprintFinder
from kicad_terrarium.core.definitions import default_footprint
from kicad_terrarium.core.discover import (
    parts_by_field,
    parts_by_symbol,
    reassign_footprints,
)
from kicad_terrarium.core.downloads import Downloads
from kicad_terrarium.core.extract import (
    SymbolDefinition,
    held_definitions,
    merge_symbols,
    pluck_symbols,
    replace_symbols,
)
from kicad_terrarium.core.formats import (
    SYMBOL_LIBRARY_VERSIONS,
    kicad_for_schematic,
    kicad_for_sheets,
    kicad_needed,
)
from kicad_terrarium.core.installed import kicads_own
from kicad_terrarium.core.io import OperationPlan
from kicad_terrarium.core.kicad import KicadSetup, find_setup
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS, LibraryKind
from kicad_terrarium.core.library import (
    LibrarySource,
    SymbolSource,
    check_vault,
    discover_libraries,
    source_definitions,
)
from kicad_terrarium.core.managed import (
    kicads_name,
    managed_description,
    name_of,
    prefix_for,
    prefix_in,
    terrarium_library_nickname,
)
from kicad_terrarium.core.matching import number_order
from kicad_terrarium.core.models import DEFAULT_LEVEL, Level, PlacedSymbol, SymbolId
from kicad_terrarium.core.neighbours import read_neighbours
from kicad_terrarium.core.portable import are_twins, existing_spelling
from kicad_terrarium.core.project import (
    ProjectRoot,
    SheetTree,
    locate_root,
    project_file_of,
    project_schematics,
    require_own_root,
)
from kicad_terrarium.core.resolve import resolve_library_details
from kicad_terrarium.core.seal_footprints import FootprintSeal
from kicad_terrarium.core.seal_models import Origin, SealedModels, VaultModels
from kicad_terrarium.core.seal_symbols import SymbolSeal, refuse_unsupported, used_symbols
from kicad_terrarium.core.sizing import Rules, choose_footprint
from kicad_terrarium.core.sources import (
    LeftPart,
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
    """``folder`` is the project or the vault that the symbol goes into.

    ``footprints`` says what became of the footprint that each copied symbol asks for.
    ``completed`` says whether the symbol was there before without its footprint.
    """

    nickname: str
    folder: Path
    destination: Path
    parents: list[str]
    footprints: list[Companion]
    completed: bool
    plan: OperationPlan


@dataclass(frozen=True)
class SealResult:
    """``missing_models`` are the paths of 3D models that lead to no file. Git LFS only has to
    download those of them that are in ``undownloaded_models``.

    ``found_models`` has the new path for each of those that did, until the seal found the model
    under its name in the project, among KiCad's own, or in the user's downloads. Then
    ``downloaded_models`` has that file. ``closed_downloads`` says that a model is missing and kt
    isn't allowed to look there. ``left_symbols`` and ``left_footprints`` are those that kt
    couldn't copy, by their names. ``named_footprints`` has the new name for each that didn't say
    which library it is from, and ``found_footprints`` the file of each that was in no library, but
    in a folder of the project or in the downloads. ``missing_sheets`` says which sheets don't
    exist, and ``gone_sheets`` which ones only the list in the project file still has.
    """

    plan: OperationPlan
    setup: KicadSetup
    level: Level
    libraries: list[SealedLibrary]
    left_out: Mapping[StockKind, Sequence[str]]
    model_files: int
    changed_model_files: int
    missing_models: tuple[str, ...]
    undownloaded_models: tuple[str, ...]
    found_models: Mapping[str, str]
    downloaded_models: Mapping[str, Path]
    closed_downloads: bool
    left_symbols: Mapping[str, LeftPart]
    left_footprints: Mapping[str, LeftPart]
    named_footprints: Mapping[str, str]
    found_footprints: Mapping[str, Path]
    missing_sheets: tuple[str, ...]
    gone_sheets: tuple[str, ...]


@dataclass(frozen=True)
class FitResult:
    plan: OperationPlan
    applied: list[tuple[str, str]]
    skipped: dict[str, list[PlacedSymbol]]
    gone_sheets: tuple[str, ...]


def _open_project(root: Path) -> tuple[ProjectRoot, OperationPlan]:
    """A project kt may change, and an empty plan limited to its folder."""
    sheet = locate_root(root)
    project_file = project_file_of(sheet)
    plan = OperationPlan(sheet.parent, protected_projects=(sheet, project_file))
    plan.guard(project_file)
    return require_own_root(sheet), plan


def _read_sheets(
    project: ProjectRoot, plan: OperationPlan, *, may_lack_sheets: bool = False
) -> tuple[dict[Path, str], SheetTree]:
    """Every reachable sheet, each remembered as an input of the plan, and how they are used."""
    tree = project_schematics(project.sheet, plan.read_text, may_lack_sheets=may_lack_sheets)
    plan.protect(*tree.sheets)
    return {sheet: plan.read_text(sheet) for sheet in tree.sheets}, tree


def _symbol_additions(source: SymbolSource) -> dict[str, SymbolDefinition]:
    """The chosen symbol and its parents, ready to copy into another library."""
    additions, missing = pluck_symbols(source_definitions(source.library), {source.symbol})
    if missing:
        raise WorkflowError(f"source is missing symbol definitions or parents: {sorted(missing)}")
    refuse_unsupported(additions, "copy")
    return additions


def _write_symbols(
    source: SymbolSource, destination: Path, companions: Companions, plan: OperationPlan
) -> tuple[list[str], bool]:
    """Plan the library with the chosen symbol in it.

    Returns the names of its parents, and whether one was there before without its footprint.
    That one gets the new name of it. Any other text for a name is another symbol.
    """
    originals = _symbol_additions(source)
    for name, definition in originals.items():
        needed = kicad_needed(int(definition.version), SYMBOL_LIBRARY_VERSIONS)
        companions.refuse_newer(f"the symbol {name}", needed)
    default = default_footprint(originals, source.symbol) or ""
    chosen = companions.finder.from_design(source.symbol, default)
    text = plan.read_text(destination) if destination.is_file() else None
    held = held_definitions(text, destination) if text is not None else {}
    additions = {
        name: companions.bring(
            name, definition, held.get(name), chosen if name == source.symbol else ""
        )
        for name, definition in originals.items()
    }
    companions.note_design(source.symbol)
    older = {
        name: additions[name]
        for name in held.keys() & originals.keys()
        if not held[name].same_as(additions[name])
        and companions.came_without(held[name], originals[name])
    }
    if text is not None and older:
        text = replace_symbols(text, older)
    output = merge_symbols(text, additions, destination)
    plan.write(destination, output, f"add {source.symbol} to {companions.nickname}")
    return sorted(additions.keys() - {source.symbol}), bool(older)


def _place_in_project(kind: LibraryKind, library: LibrarySource, project_dir: Path) -> Path:
    """The project's library for the parts that are plucked from this one."""
    folder = (project_dir / kind.sealed_folder).joinpath(*library.folders)
    return existing_spelling(project_dir, folder / f"{library.nickname}{kind.suffix}")


class _Workbench:
    """A library of a project that takes plucked parts, once kt is sure that it owns it."""

    def __init__(
        self, kind: LibraryKind, library: LibrarySource, setup: KicadSetup, plan: OperationPlan
    ) -> None:
        self.kind = kind
        self.library = library
        self.plan = plan
        self.project_dir = setup.project_dir
        self.nickname = terrarium_library_nickname(setup.prefix, library.nickname, *library.folders)
        self.place = _place_in_project(kind, library, setup.project_dir)
        self.tables = SourceTables(kind, setup, plan)
        claimed, self.entry = self.tables.claim(self.nickname, self.place)
        if claimed.resolve() != self.place.resolve():
            raise WorkflowError(
                f"{self.nickname!r} already points at a different project-local library: {claimed}"
            )

    def register(self, *, changed: bool) -> None:
        """Plan its row in the project's table. ``changed`` says whether it gets a new part."""
        if changed and self.place in self.tables.unregistered:
            raise WorkflowError(self.tables.unregistered[self.place])
        if changed:
            others = self.tables.other_users(self.place, ignoring={self.nickname})
            refuse_shared_change(self.place, others)
        if self.entry is not None and not self.entry.hidden:
            return
        table = self.project_dir / self.kind.table_name
        text = self.plan.read_text(table) if table.is_file() else None
        row = NewRow(
            project_uri(self.project_dir, self.place),
            managed_description("workbench", [self.library.selector]),
        )
        text = set_rows(text, table.name, {self.nickname: row})
        self.plan.write(table, text, f"register {self.nickname}")


def _registered_footprints(setup: KicadSetup, plan: OperationPlan) -> dict[str, Path]:
    """The footprint libraries in a project's own table."""
    tables = resolve_library_details(setup, table_name=FOOTPRINTS.table_name)
    plan.expect(tables.inputs)
    libraries = tables.libraries.items()
    return {name: item.path for name, item in libraries if item.entry.scope == "project"}


def plan_pluck(source: SymbolSource, root: Path, name: str | None = None) -> TransferResult:
    """Plan to bring one symbol into a project, with its footprint and 3D models.

    ``name`` is for the project's libraries of such parts, if it has none yet.
    """
    project, plan = _open_project(root)
    for file in source.library.files:
        plan.guard(file)
    setup = _find_setup(project.sheet, name)
    workbench = _Workbench(SYMBOLS, source.library, setup, plan)
    kicad = kicad_for_sheets([plan.read_text(project.sheet)])
    finder = FootprintFinder(source.library, plan, kicad)
    models = SealedModels(finder.origin, plan, kicad, Origin(setup))
    beside = _place_in_project(FOOTPRINTS, source.library, setup.project_dir)
    registered = _registered_footprints(setup, plan)

    def at_home(library: str, name: str) -> Path | None:
        file = registered.get(library, setup.project_dir) / f"{name}.kicad_mod"
        return file if library in registered and file.is_file() else None

    rows = resolve_library_details(setup, table_name=FOOTPRINTS.table_name).rows

    def is_kicads(library: str) -> bool:
        return kicads_own(setup, FOOTPRINTS, library, rows.get(library)) == library

    companions = Companions(
        workbench.nickname,
        beside,
        finder,
        models,
        plan,
        kicad=kicad,
        at_home=at_home,
        is_kicads=is_kicads,
        is_copy=lambda library: library.startswith(setup.prefix),
        newer_first="save the project with KiCad {kicad} first",
    )

    parents, completed = _write_symbols(source, workbench.place, companions, plan)
    workbench.register(changed=bool(plan.changes))
    companions.write()
    if companions.needed:
        footprints = _Workbench(FOOTPRINTS, source.library, setup, plan)
        footprints.register(changed=companions.changed)
    return TransferResult(
        workbench.nickname,
        setup.project_dir,
        workbench.place,
        parents,
        companions.found,
        completed,
        plan,
    )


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


def _file_in_vault(vault: Path, library: str) -> Path:
    """The file of a library in a vault folder, which may be new. ``library`` is its path there."""
    parts = Path(library).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise WorkflowError("vault sub-library path is invalid")
    for part in parts:
        validate_library_nickname(part)
        if part.casefold().endswith(".kicad_symdir"):
            raise WorkflowError(f"{part} is an unpacked library, which kt can't add to")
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
    return vault.joinpath(*parts[:-1], f"{parts[-1]}.kicad_sym")


def _refuse_other_spelling(beside: Path, way_out: str) -> None:
    """Raise if the vault has this folder in another spelling, which only Linux keeps apart."""
    there = beside.parent.iterdir() if beside.parent.is_dir() else ()
    twin = next((path for path in there if are_twins(path.name, beside.name)), None)
    if twin is not None:
        raise WorkflowError(
            f"the vault already has {twin}, and {beside.name} would differ from it only in upper "
            f"and lower case; {way_out}"
        )


def plan_sprout(
    source: SymbolSource,
    vault: Path,
    *,
    library: str | None = None,
) -> TransferResult:
    """Plan to bring one symbol into the vault, with its footprint and 3D models beside it.

    The vault is one library or a folder of them.
    """
    check_vault(vault)
    if vault.suffix == ".kicad_sym":
        nickname = vault.stem
        if library not in {None, nickname}:
            raise WorkflowError(
                f"file vault has one library named {nickname!r}; --library cannot change it"
            )
        destination = vault.resolve()
        folder = destination.parent
        way_out = "rename one of the two"
    else:
        destination = _file_in_vault(vault, library or _library_in_vault(source.library, vault))
        nickname = destination.stem
        folder = vault
        way_out = "choose another library with --library, or rename one of the two"
    plan = OperationPlan(folder)
    for file in source.library.files:
        plan.guard(file)
    finder = FootprintFinder(source.library, plan)
    home = FootprintFinder(LibrarySource(nickname, (destination,)), plan)
    models = VaultModels(destination, finder.origin, plan, finder.kicad, home.origin)
    beside = destination.with_suffix(FOOTPRINTS.suffix)
    for folder_of_kt in (beside, models.folder):
        _refuse_other_spelling(folder_of_kt, way_out)
    companions = Companions(
        nickname,
        beside,
        finder,
        models,
        plan,
        kicad=home.kicad,
        at_home=home.find,
        way_out=way_out,
    )
    parents, completed = _write_symbols(source, destination, companions, plan)
    companions.write()
    return TransferResult(
        nickname, folder.resolve(), destination, parents, companions.found, completed, plan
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


@dataclass(frozen=True)
class _Lost:
    """The used parts that kt can't copy, by their full names, each with the reason."""

    symbols: Mapping[str, str] = field(default_factory=dict)
    footprints: Mapping[str, str] = field(default_factory=dict)

    def is_all_of(self, other: _Lost) -> bool:
        """Whether another plan has found no others."""
        return (
            self.symbols.keys() == other.symbols.keys()
            and self.footprints.keys() == other.footprints.keys()
        )


def plan_seal(root: Path, level: Level = DEFAULT_LEVEL, name: str | None = None) -> SealResult:
    """Copy the parts that others don't have into the project, under names of its own.

    ``PORTABLE`` leaves out what KiCad itself ships, as ``verify_project`` accepts it.

    First come the symbols and then the footprints, each with their libraries and what refers
    to them. The symbols need the new names of the footprints. The sheets refer to both, so
    they are written at the end. A part that is lost keeps its name. That can change what its
    library needs, so the plan is made again without it. A missing sheet doesn't stop the others,
    but then nothing leaves the project, because that sheet may need it.
    """
    lost, downloads = _Lost(), Downloads()
    while True:
        outcome = _plan_seal(root, level, name, lost, downloads)
        if isinstance(outcome, SealResult):
            return outcome
        lost = outcome


def _with_parts(
    left: Mapping[str, str], owners: Mapping[str, Sequence[str]]
) -> dict[str, LeftPart]:
    """What stays as it is and why, with the parts that need it."""
    return {
        name: LeftPart(tuple(sorted(owners.get(name, ()), key=number_order)), reason)
        for name, reason in sorted(left.items())
    }


def _find_setup(root: Path, name: str | None) -> KicadSetup:
    """The KiCad here for copies with this name. Those that the project has already keep theirs."""
    setup = find_setup(root)
    if name is None:
        return setup
    prefix = prefix_for(name)
    if setup.own_prefix not in ("", prefix):
        raise WorkflowError(
            f"the copies in this project are called {name_of(setup.own_prefix)} already, and kt "
            "can't rename them; leave --name out"
        )
    return replace(setup, chosen_prefix=prefix)


def _plan_seal(
    root: Path, level: Level, name: str | None, lost: _Lost, downloads: Downloads
) -> SealResult | _Lost:
    """A plan that leaves the lost parts alone, or these with others that are lost as well."""
    project, plan = _open_project(root)
    sheets, tree = _read_sheets(project, plan, may_lack_sheets=True)
    neighbours = read_neighbours(
        project.project_file, plan, unknown=bool(tree.problems), listed=bool(tree.gone)
    )
    used = used_symbols(sheets)
    setup = _find_setup(project.sheet, name)
    stock = _parts_of_kicad(sheets) if level is Level.PORTABLE else None

    footprints = FootprintSeal(
        project.sheet, sheets, plan, setup, stock, lost.footprints, neighbours, downloads
    )
    symbols = SymbolSeal(
        footprints.sheets,
        used,
        plan,
        setup,
        stock,
        lost.symbols,
        footprints.name_after,
        footprints.is_nowhere,
        neighbours,
    )
    libraries = symbols.write_libraries() + footprints.write_libraries()
    found = _Lost(symbols.lost, footprints.lost)
    if not lost.is_all_of(found):
        return found
    symbols.write_table()
    sheets = footprints.repointed_sheets(symbols.repointed_sheets())
    footprints.write_board()
    footprints.write_rules()
    footprints.write_table()
    changed_model_files = footprints.models.write()
    missing_models = footprints.missing_models()
    undownloaded = missing_models & footprints.models.undownloaded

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
        tuple(sorted(missing_models)),
        tuple(sorted(undownloaded)),
        dict(sorted(footprints.models.corrected.items())),
        dict(sorted(footprints.models.downloaded.items())),
        missing_models != undownloaded and downloads.is_closed,
        _with_parts(symbols.left, parts_by_symbol(symbols.sheets, tree.places)),
        _with_parts(footprints.left, parts_by_field(footprints.sheets, "footprint", tree.places)),
        {name: footprints.name_after(full) for name, full in footprints.named.items()},
        dict(sorted(footprints.found.items())),
        tuple(problem.message for problem in tree.problems),
        tuple(tree.gone),
    )


def plan_fit(root: Path, rules: Rules) -> FitResult:
    project, plan = _open_project(root)
    prefix = prefix_in(project.sheet.parent)
    applied: list[tuple[str, str]] = []
    skipped: dict[str, list[PlacedSymbol]] = {}

    def decide(item: PlacedSymbol) -> str | None:
        if item.footprint or not item.on_board or item.dnp:
            return None
        library = kicads_name(prefix, item.symbol_id.library)
        choice = choose_footprint(SymbolId(library, item.symbol_id.name), item.value, rules)
        if choice.reason is not None:
            skipped.setdefault(choice.reason, []).append(item)
        return choice.footprint

    sheets, tree = _read_sheets(project, plan)
    for sheet, text in sheets.items():
        output, changed = reassign_footprints(text, decide, tree.places.get(sheet, ()))
        if changed:
            plan.write(sheet, output, f"apply fit profile {rules.name}")
            applied += changed
    return FitResult(plan, applied, skipped, tuple(tree.gone))
