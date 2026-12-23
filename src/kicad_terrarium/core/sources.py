"""Decide what sealing does with each library a project uses.

Symbol and footprint libraries follow the same rules, so both halves of a seal
plan share this module. It reads library tables and decides; it writes nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from statistics import median_low

from kicad_terrarium.core.extract import SymbolDefinition, pluck_symbols, symbol_definitions
from kicad_terrarium.core.fingerprints import (
    fingerprints_in_sheet,
    fingerprints_on_board,
    footprint_fingerprint,
    symbol_fingerprint,
)
from kicad_terrarium.core.io import OperationPlan, read_utf8, refuse_link
from kicad_terrarium.core.kicad import KicadSetup
from kicad_terrarium.core.library import symbol_files
from kicad_terrarium.core.managed import (
    TERRARIUM_LIBRARY_DIRECTORY,
    TERRARIUM_LIBRARY_PREFIX,
    is_terrarium_managed,
    managed_description,
    terrarium_library_nickname,
)
from kicad_terrarium.core.models import LibraryEntry, ResolutionResult, TableRow
from kicad_terrarium.core.portable import (
    PathError,
    ProjectFiles,
    are_twins,
    existing_spelling,
    path_in_project,
)
from kicad_terrarium.core.project import own_entries
from kicad_terrarium.core.resolve import (
    project_rows,
    resolve_library_details,
)
from kicad_terrarium.core.stock import StockKind, StockLibraries, stock_libraries, stock_name
from kicad_terrarium.core.tables import (
    KICAD_TYPE,
    TABLE_TYPE,
    NewRow,
    remove_rows,
    set_rows,
    validate_library_nickname,
)

_CLEARLY_LATER = 3600


class WorkflowError(ValueError):
    """A complete operation cannot be planned without risking bad output."""


@dataclass(frozen=True)
class LibraryKind:
    """What differs between symbol libraries and footprint libraries.

    ``copies`` finds the fingerprints of the project's own copies of a part, which are in
    its sheets or on its board. ``home`` names that place.
    """

    part: str
    stock: StockKind
    contacts: str
    noun: str
    table_name: str
    suffix: str
    unpacked_suffix: str
    is_folder: bool
    sealed_folder: Path
    sealed_mode: str
    home: str
    copies: Callable[[str, str], set[str]]


SYMBOLS = LibraryKind(
    part="symbol",
    stock="symbols",
    contacts="pins",
    noun="symbol library",
    table_name="sym-lib-table",
    suffix=".kicad_sym",
    unpacked_suffix=".kicad_symdir",
    is_folder=False,
    sealed_folder=TERRARIUM_LIBRARY_DIRECTORY,
    sealed_mode="sealed",
    home="sheets",
    copies=fingerprints_in_sheet,
)
FOOTPRINTS = LibraryKind(
    part="footprint",
    stock="footprints",
    contacts="pads",
    noun="footprint library",
    table_name="fp-lib-table",
    suffix=".pretty",
    unpacked_suffix=".pretty",
    is_folder=True,
    sealed_folder=TERRARIUM_LIBRARY_DIRECTORY / "footprints",
    sealed_mode="sealed-footprints",
    home="board",
    copies=fingerprints_on_board,
)


class SourceCase(Enum):
    """Where a used library comes from, which decides what sealing does with it."""

    OWNED = "inside the project and kept by the user: leave it alone"
    SEALED = "kt's own copy: rebuild it in place"
    LEGACY = "kt's own copy from before Terrarium__ names: move it to one"
    PROJECT_ROW = "outside, through the project's table: copy it in and drop the row"
    SHARED = "outside, through a global or nested table: copy it in"
    UNREGISTERED = "inside the project but in no library table: register it where it is"
    MISSING = "not registered, or registered with nothing there to read"


@dataclass(frozen=True)
class UsedLibrary:
    """One nickname the project uses. ``path`` is expanded with links not followed.

    ``problem`` says why nothing can be read for a missing library. One that is only
    ``switched_off`` is here, so its parts are too.
    """

    nickname: str
    case: SourceCase
    path: Path | None = None
    entry: LibraryEntry | None = None
    row: TableRow | None = None
    problem: str = ""
    switched_off: bool = False


def refuse_shared_change(path: Path, other_users: Collection[str]) -> None:
    """Raise when changing ``path`` would also change a library under another name."""
    if other_users:
        names = ", ".join(sorted(other_users))
        raise WorkflowError(
            f"{path} needs changes, but it is also registered as {names}; copy it to a new file, "
            f"point {names} at the copy, then try again"
        )


@dataclass
class SealGroup:
    """One managed library to build, and the used libraries it is built from.

    ``dropped`` names those that leave the project's table, because their row leads out of
    the project.
    """

    nickname: str
    destination: Path
    hidden: bool
    description: str
    members: list[UsedLibrary] = field(default_factory=list)
    other_users: list[str] = field(default_factory=list)
    edited: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    unregistered: str = ""

    def refuse_change(self, *, adding: bool = False) -> None:
        """Raise when the library isn't kt's alone to change.

        One that no table lists may be what a seal that was cut off has left. Then nothing
        in it needs to change, and only the rest is added.
        """
        if self.unregistered and not adding:
            raise WorkflowError(self.unregistered)
        refuse_shared_change(self.destination, self.other_users)

    @property
    def sources(self) -> tuple[str, ...]:
        return tuple(sorted(member.nickname for member in self.members))

    @property
    def origins(self) -> tuple[Path, ...]:
        """The files or folders outside the project that parts are copied from."""
        outside = {SourceCase.SHARED, SourceCase.PROJECT_ROW}
        return tuple(m.path for m in self.members if m.case in outside and m.path is not None)

    @property
    def whereabouts(self) -> str:
        """Where kt looked for this library's parts, for an error message."""
        problems = [member.problem for member in self.members if member.problem]
        places = [str(member.path) for member in self.members if member.path is not None]
        return "; ".join([*problems, *([f"looked in {', '.join(places)}"] if places else [])])


@dataclass(frozen=True)
class SealedLibrary:
    """One library in a seal plan.

    ``removed`` and ``replaced`` name what the project's current copy loses or gets a
    different version of, so a preview can say so before anything happens. ``dropped``
    names the outside libraries that leave the project's table, with all their other parts.
    ``edited`` names the parts that keep a library of KiCad's from being left out, and
    ``recovered`` has the IDs of those that only the project's own copies still had.
    """

    kind: LibraryKind
    nickname: str
    used: int
    kept: int
    changed: bool
    sources: tuple[str, ...]
    removed: tuple[str, ...] = ()
    replaced: tuple[str, ...] = ()
    origins: tuple[Path, ...] = ()
    dropped: tuple[str, ...] = ()
    edited: tuple[str, ...] = ()
    recovered: tuple[str, ...] = ()
    registered: Path | None = None


@dataclass
class TableEdit:
    """Rows to register and remove in one project library table."""

    table_name: str
    rows: dict[str, NewRow] = field(default_factory=dict)
    removed: set[str] = field(default_factory=set)

    def apply(self, text: str | None) -> str | None:
        """The edited table, or None when it can stay as it is."""
        edited = text
        if edited is not None and self.removed:
            edited = remove_rows(edited, self.table_name, self.removed)
        if self.rows:
            edited = set_rows(edited, self.table_name, dict(sorted(self.rows.items())))
        return edited if edited != text else None


@dataclass
class SealSources:
    """What to do with every used library of one kind."""

    table: TableEdit
    left_out: list[str] = field(default_factory=list)
    edited: Mapping[str, list[str]] = field(default_factory=dict)
    owned: list[UsedLibrary] = field(default_factory=list)
    groups: dict[str, SealGroup] = field(default_factory=dict)
    renamed: dict[str, str] = field(default_factory=dict)
    retired: list[Path] = field(default_factory=list)

    def offer(self, nickname: str) -> None:
        """Show a library in KiCad's chooser, because it has parts that no other library has."""
        self.table.rows[nickname] = replace(self.table.rows[nickname], hidden=False)


def project_uri(project_dir: Path, path: Path) -> str:
    """A table or model path that still works after the project folder moves."""
    resolved = path.resolve()
    if not resolved.is_relative_to(project_dir):
        raise WorkflowError(f"project library is outside the project: {path}")
    return f"${{KIPRJMOD}}/{ProjectFiles(project_dir).spelled(resolved)}"


def works_elsewhere(project_dir: Path, written: str) -> bool:
    """Whether a table path leads to the same place in a copy of the project."""
    try:
        ProjectFiles(project_dir).find(path_in_project(written))
    except PathError:
        return False
    return True


def _identity(path: Path) -> tuple[int, int] | None:
    """What makes two spellings of a path the same file, or None if it's absent."""
    try:
        status = path.stat()
    except OSError:
        return None
    return status.st_dev, status.st_ino


def kicads_own(
    setup: KicadSetup, kind: LibraryKind, nickname: str, row: TableRow | None
) -> str | None:
    """The library of KiCad itself that a nickname means here and on other computers.

    ``row`` is the one that decides here. A library of the user's own behind the same name,
    or behind a folder variable that was changed here, is not what others would find. That
    KiCad isn't installed here, or that the user switched its library off, changes nothing.
    """
    if row is None:
        return nickname
    library = stock_name(nickname, row.entry if row.entry.scope == "project" else None)
    if library is None:
        return None
    folder = setup.share / kind.stock
    shipped = {
        (folder / f"{library}{suffix}").resolve() for suffix in (kind.suffix, kind.unpacked_suffix)
    }
    return library if row.path is not None and row.path.resolve() in shipped else None


def _saved(path: Path) -> float:
    """When a file or folder was last changed. One that isn't there counts as very old."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _fingerprints_here(
    kind: LibraryKind,
    path: Path,
    names: Collection[str],
    since: float,
    read_text: Callable[[Path], str],
) -> dict[str, str]:
    """The parts of one library whose file was saved after ``since``, with fingerprints."""
    if kind.is_folder:
        modules = {name: path / f"{name}.kicad_mod" for name in names}
        return {
            name: footprint_fingerprint(read_text(module))
            for name, module in modules.items()
            if _saved(module) > since
        }
    files = symbol_files(path) if path.is_dir() else (path,)
    later = {file for file in files if _saved(file) > since}
    definitions: dict[str, SymbolDefinition] = {}
    for file in files if later else ():
        definitions.update(symbol_definitions(read_text(file), file))
    found: dict[str, str] = {}
    for name in names:
        parts, missing = pluck_symbols(definitions, {name})
        if not missing and any(part.origin in later for part in parts.values()):
            found[name] = symbol_fingerprint(part.block for part in parts.values())
    return found


def edited_parts(
    setup: KicadSetup,
    kind: LibraryKind,
    visible: ResolutionResult,
    wanted: Mapping[str, Collection[str]],
    stock: StockLibraries | None,
    documents: Collection[str],
    read_text: Callable[[Path], str] = read_utf8,
) -> dict[str, list[str]]:
    """Used parts that somebody changed in KiCad's own libraries on this computer, by library.

    The files of an installation are all about equally old. Only those that were saved
    clearly later are compared with the releases, so an untouched KiCad is never read.
    ``stock`` is for the KiCad that the project needs, and the one that is installed here
    may be another.

    ``documents`` are the sheets or the board. While they hold KiCad's own version of a
    part, the project doesn't need the changed one, and everybody has what it uses.
    """
    folder = setup.share / kind.stock
    suffixes = {kind.suffix, kind.unpacked_suffix}
    libraries = [path for path in folder.glob("*") if path.suffix in suffixes]
    if stock is None or not libraries:
        return {}
    since = median_low(map(_saved, libraries)) + _CLEARLY_LATER
    edited: dict[str, list[str]] = {}
    for nickname, names in wanted.items():
        library = kicads_own(setup, kind, nickname, visible.rows.get(nickname))
        if library is None or nickname not in visible.libraries:
            continue
        path = visible.libraries[nickname].path
        try:
            here = _fingerprints_here(kind, path, names, since, read_text)
        except (OSError, ValueError):
            continue
        for name, fingerprint in sorted(here.items()):
            released = {
                item
                for listed in (stock, stock_libraries(setup.version.major) or stock)
                for item in listed.fingerprints(kind.stock, library, name)
            }
            if not released or fingerprint in released:
                continue
            part = f"{nickname}:{name}"
            copies = {item for text in documents for item in kind.copies(text, part)}
            if not copies or not copies <= released:
                edited.setdefault(nickname, []).append(name)
    return edited


class SourceTables:
    """The libraries of one kind that a project can see, and who owns each file.

    A plan that is made from them depends on every table that was read.
    """

    def __init__(self, kind: LibraryKind, setup: KicadSetup, plan: OperationPlan) -> None:
        self.kind = kind
        self.setup = setup
        self.project_dir = setup.project_dir
        self.visible = resolve_library_details(setup, table_name=kind.table_name)
        plan.expect(self.visible.inputs)
        self.rows = project_rows(setup, table_name=kind.table_name)
        listed = [(row.entry.nickname, row.path) for row in self.rows if row.path is not None]
        listed += [(name, library.path) for name, library in self.visible.libraries.items()]
        self._places = [(name, path.resolve(), _identity(path)) for name, path in listed]
        self.claimed: list[Path] = []
        self.unregistered: dict[Path, str] = {}

    def row(self, nickname: str) -> TableRow | None:
        """The project's own enabled row for a nickname, if it has one."""
        rows = [row for row in self.rows if row.entry.nickname == nickname and row.entry.enabled]
        if len(rows) > 1:
            raise WorkflowError(
                f"{nickname!r} is registered more than once in {self.kind.table_name}"
            )
        return rows[0] if rows else None

    def leads_out(self, row: TableRow | None) -> bool:
        """Whether a row of the project's own table can only work on some computers."""
        if row is None or row.entry.library_type == TABLE_TYPE:
            return False
        return row.path is None or not row.path.resolve().is_relative_to(self.project_dir)

    def classify(self, nickname: str) -> UsedLibrary:
        """Work out which case one used library is."""
        row = self.row(nickname)
        seen = self.visible.libraries.get(nickname)
        entry = row.entry if row is not None else (seen.entry if seen is not None else None)
        if seen is None:
            if nickname not in self.visible.problems and row is None:
                local = self._unregistered(nickname)
                if local is not None:
                    return UsedLibrary(nickname, SourceCase.UNREGISTERED, local)
            problem = self.visible.problems.get(nickname)
            return UsedLibrary(
                nickname,
                SourceCase.MISSING,
                entry=entry,
                row=row,
                problem=problem.message if problem is not None else self._not_registered(nickname),
                switched_off=problem is not None and problem.code == "disabled",
            )
        if not seen.path.resolve().is_relative_to(self.project_dir):
            direct = row is not None and row.entry.library_type == KICAD_TYPE
            case = SourceCase.PROJECT_ROW if direct else SourceCase.SHARED
        elif not is_terrarium_managed(entry):
            case = SourceCase.OWNED
        elif nickname.startswith(TERRARIUM_LIBRARY_PREFIX):
            case = SourceCase.SEALED
        else:
            case = SourceCase.LEGACY
        return UsedLibrary(nickname, case, seen.path, entry, row)

    def comes_with_kicad(
        self, nickname: str, names: Collection[str], stock: StockLibraries
    ) -> bool:
        """Whether everybody who has this version of KiCad has the used parts already."""
        library = kicads_own(self.setup, self.kind, nickname, self.visible.rows.get(nickname))
        return library is not None and stock.always_has(self.kind.stock, library, names)

    def _unregistered(self, nickname: str) -> Path | None:
        """The project's only library file with this name, which no table mentions."""
        if nickname.startswith(TERRARIUM_LIBRARY_PREFIX):
            return None
        names = {f"{nickname}{suffix}" for suffix in (self.kind.suffix, self.kind.unpacked_suffix)}
        managed = existing_spelling(
            self.project_dir, self.project_dir / TERRARIUM_LIBRARY_DIRECTORY
        )
        found = [
            path
            for path in own_entries(self.project_dir)
            if path.name in names and not path.is_relative_to(managed)
        ]
        if len(found) > 1:
            places = ", ".join(str(path.relative_to(self.project_dir)) for path in found)
            raise WorkflowError(
                f"{nickname} isn't registered in {self.kind.table_name}, and the project has "
                f"several libraries with that name: {places}; register the right one in KiCad"
            )
        return found[0] if found else None

    def _not_registered(self, nickname: str) -> str:
        table = self.setup.global_table(self.kind.table_name)
        others = f" or in {table}" if table is not None else ""
        reason = (
            f"{nickname} isn't registered in the project's {self.kind.table_name}{others}; add it "
            f"in KiCad under Preferences > Manage {self.kind.part.capitalize()} Libraries..."
        )
        return "; ".join([reason, *self.setup.notes])

    def other_users(self, path: Path, *, ignoring: Collection[str]) -> list[str]:
        """Other nicknames that would change if ``path`` were rebuilt or removed.

        A folder registered as a symbol library includes every file directly in
        it. Disabled rows count: the user still expects that file to be there.
        """
        place, identity = path.resolve(), _identity(path)
        places = {place} if self.kind.is_folder else {place, place.parent}
        return sorted(
            {
                name
                for name, other, other_identity in self._places
                if name not in ignoring
                and (other in places or (identity is not None and identity == other_identity))
            }
        )

    def _is_output(self, path: Path) -> bool:
        """Whether a path has the shape and place of a library kt builds."""
        return (
            path.resolve().is_relative_to(self.project_dir)
            and path.suffix == self.kind.suffix
            and (not path.exists() or path.is_dir() == self.kind.is_folder)
        )

    def claim(self, nickname: str, default: Path) -> tuple[Path, LibraryEntry | None]:
        """Where the managed library ``nickname`` lives, once kt is sure it owns it.

        A registered library has to carry kt's own description. A new one needs a
        name and a place that nothing uses yet.
        """
        row = self.row(nickname)
        if row is not None and row.path is None:
            raise WorkflowError(
                f"{nickname}: its path uses a variable that isn't defined: {row.entry.uri}"
            )
        if row is not None and row.path is not None:
            if (
                not is_terrarium_managed(row.entry)
                or row.entry.library_type != KICAD_TYPE
                or not self._is_output(row.path)
            ):
                raise WorkflowError(
                    f"{nickname}: this reserved name is already used by a {self.kind.noun} "
                    "that kt doesn't manage"
                )
            refuse_link(row.path, self.project_dir)
            return row.path, row.entry
        if any(row.entry.nickname == nickname for row in self.rows):
            raise WorkflowError(
                f"{nickname} is switched off in {self.kind.table_name}; "
                "switch it on or remove its row, then try again"
            )
        if nickname in self.visible.libraries:
            raise WorkflowError(
                f"{nickname}: this reserved name already exists outside the project's own table"
            )
        place = existing_spelling(self.project_dir, default)
        twin = next((p for p in (place, *self.claimed) if are_twins(p.name, default.name)), None)
        if twin is not None:
            raise WorkflowError(
                f"{twin.relative_to(self.project_dir)} and {default.name} differ only in upper and "
                "lower case, which most Mac and Windows disks can't store side by side; rename one "
                "of the two libraries in KiCad, or remove the one that the project doesn't need"
            )
        self.claimed.append(place)
        refuse_link(place, self.project_dir)
        if place.exists():
            self.unregistered[place] = (
                f"{place} already exists, but {self.kind.table_name} doesn't register it as "
                f"{nickname}, so kt won't take it over; register it or move it away"
            )
        return place, None

    def target(self, used: UsedLibrary) -> tuple[str, Path, LibraryEntry | None]:
        """The managed library a source goes into: its name, place and current row."""
        if used.case is SourceCase.SEALED and used.row is None and used.path is not None:
            if not self._is_output(used.path):
                raise WorkflowError(
                    f"{used.nickname}: a managed {self.kind.noun} has to be a "
                    f"{self.kind.suffix} {'folder' if self.kind.is_folder else 'file'}"
                )
            refuse_link(used.path, self.project_dir)
            return used.nickname, used.path, used.entry
        named = used.nickname.startswith(TERRARIUM_LIBRARY_PREFIX) and used.case in {
            SourceCase.SEALED,
            SourceCase.MISSING,
        }
        nickname = used.nickname if named else terrarium_library_nickname(used.nickname)
        default = self.project_dir / self.kind.sealed_folder / f"{used.nickname}{self.kind.suffix}"
        destination, entry = self.claim(nickname, default)
        return nickname, destination, entry

    def everybody_has(self, used: UsedLibrary) -> bool:
        """Whether every KiCad offers the original of a sealed library in its chooser.

        Then the copy can be hidden there. One of the user's own library can't, because
        for everybody else it is the only one.
        """
        row = None if used.case is SourceCase.LEGACY else self.visible.rows.get(used.nickname)
        library = kicads_own(self.setup, self.kind, used.nickname, row)
        stock = stock_libraries(self.setup.version.major)
        if library is None or stock is None:
            return False
        return stock.has_library(self.kind.stock, library)


def _keep_owned(tables: SourceTables, used: UsedLibrary, result: SealSources) -> None:
    """Leave a user's library alone, apart from making its own row portable."""
    row = used.row
    if row is not None and row.entry.library_type != KICAD_TYPE:
        raise WorkflowError(
            f"{used.nickname}: direct project nickname is already used by "
            f"a {row.entry.library_type!r} entry"
        )
    result.owned.append(used)
    if used.path is None or (
        row is not None
        and row.path is not None
        and row.path.resolve() == used.path.resolve()
        and works_elsewhere(tables.project_dir, row.entry.uri)
    ):
        return
    described = used.entry.description if used.entry is not None else ""
    result.table.rows[used.nickname] = NewRow(
        project_uri(tables.project_dir, used.path),
        described
        or f"Project-local {tables.kind.noun}; portable registration maintained by kicad-terrarium",
        hidden=used.entry is not None and used.entry.hidden,
    )


def _add_to_group(tables: SourceTables, used: UsedLibrary, result: SealSources) -> None:
    """Send a library kt has to copy or rebuild to its managed counterpart."""
    nickname, destination, entry = tables.target(used)
    if nickname != used.nickname:
        result.renamed[used.nickname] = nickname
    group = result.groups.get(nickname)
    if group is None:
        group = SealGroup(
            nickname,
            destination,
            hidden=entry.hidden
            if entry is not None
            else used.nickname not in result.edited and tables.everybody_has(used),
            description=entry.description if entry is not None else "",
            unregistered=tables.unregistered.get(destination, ""),
        )
        result.groups[nickname] = group
    elif group.destination != destination:
        raise WorkflowError(f"{nickname}: its sources lead to different project destinations")
    group.members.append(used)
    group.edited += result.edited.get(used.nickname, [])
    if used.case is SourceCase.PROJECT_ROW or (
        used.case is SourceCase.MISSING and tables.leads_out(used.row)
    ):
        group.dropped.append(used.nickname)
    if used.case is SourceCase.LEGACY or used.nickname in group.dropped:
        result.table.removed.add(used.nickname)


def _retired_file(tables: SourceTables, used: UsedLibrary, result: SealSources) -> Path | None:
    """The old copy of a migrated library, when nothing needs it any more."""
    old = tables.project_dir / "library" / f"{used.nickname}{tables.kind.suffix}"
    if (
        used.case is not SourceCase.LEGACY
        or tables.kind.is_folder
        or used.row is None
        or used.path is None
        or old.is_symlink()
        or not old.is_file()
        or old.resolve() != used.path.resolve()
        or any(old.resolve() == group.destination.resolve() for group in result.groups.values())
        or tables.other_users(old, ignoring={used.nickname})
    ):
        return None
    return old


def plan_sources(
    tables: SourceTables,
    wanted: Mapping[str, Collection[str]],
    stock: StockLibraries | None = None,
    documents: Collection[str] = (),
    read_text: Callable[[Path], str] = read_utf8,
) -> SealSources:
    """Decide what sealing does with every used library.

    ``wanted`` holds the used parts of each library. With ``stock``, the libraries that
    KiCad itself ships stay where they are, unless one of these parts was changed here; see
    ``edited_parts``, which also explains ``documents``.
    """
    table = tables.project_dir / tables.kind.table_name
    if wanted and table.is_file() and not table.resolve().is_relative_to(tables.project_dir):
        raise WorkflowError(f"project {table.name} resolves outside the project")
    edited = edited_parts(
        tables.setup, tables.kind, tables.visible, wanted, stock, documents, read_text
    )
    result = SealSources(TableEdit(tables.kind.table_name), edited=edited)
    for nickname, names in wanted.items():
        validate_library_nickname(nickname)
        if (
            stock is not None
            and nickname not in result.edited
            and tables.comes_with_kicad(nickname, names, stock)
        ):
            result.left_out.append(nickname)
            continue
        used = tables.classify(nickname)
        if used.case in {SourceCase.OWNED, SourceCase.UNREGISTERED}:
            _keep_owned(tables, used, result)
        else:
            _add_to_group(tables, used, result)
    for group in result.groups.values():
        group.other_users = tables.other_users(
            group.destination, ignoring={group.nickname, *result.table.removed}
        )
        result.table.rows[group.nickname] = NewRow(
            project_uri(tables.project_dir, group.destination),
            group.description or managed_description(tables.kind.sealed_mode, set(group.sources)),
            hidden=group.hidden,
        )
        for member in group.members:
            retired = _retired_file(tables, member, result)
            if retired is not None:
                result.retired.append(retired)
    return result
