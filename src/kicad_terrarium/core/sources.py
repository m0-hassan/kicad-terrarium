"""Decide what sealing does with each library a project uses.

Symbol and footprint libraries follow the same rules, so both halves of a seal
plan share this module. It reads the library tables and decides. The libraries
themselves are up to ``core.seal_symbols`` and ``core.seal_footprints``.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from kicad_terrarium.core.installed import InstalledLibraries
from kicad_terrarium.core.io import OperationPlan, refuse_link
from kicad_terrarium.core.kicad import KicadSetup
from kicad_terrarium.core.kinds import LibraryKind
from kicad_terrarium.core.managed import (
    is_terrarium_managed,
    managed_description,
    terrarium_library_nickname,
)
from kicad_terrarium.core.models import LibraryEntry, TableRow
from kicad_terrarium.core.portable import (
    PathError,
    ProjectFiles,
    are_twins,
    existing_spelling,
    named_after,
)
from kicad_terrarium.core.resolve import (
    project_rows,
    resolve_library_details,
)
from kicad_terrarium.core.stock import StockLibraries, stock_libraries
from kicad_terrarium.core.tables import (
    KICAD_TYPE,
    PROJECT_PREFIX,
    TABLE_TYPE,
    NewRow,
    remove_rows,
    set_rows,
    validate_library_nickname,
)


class WorkflowError(ValueError):
    """A complete operation cannot be planned without risking bad output."""


class SourceCase(Enum):
    """Where a used library comes from, which decides what sealing does with it."""

    OWNED = "inside the project and kept by the user: leave it alone"
    SEALED = "kt's own copy: rebuild it in place"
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
class LeftPart:
    """A used symbol or footprint that keeps its name, because kt can't copy it.

    ``parts`` has the references of the parts that use it, and ``reason`` says why.
    """

    parts: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class SealedLibrary:
    """One library in a seal plan.

    ``removed`` and ``replaced`` name what the project's current copy loses or gets a
    different version of, so a preview can say so before anything happens. ``dropped``
    names the outside libraries that leave the project's table, with all their other parts.
    ``edited`` names the parts that keep a library of KiCad's from being left out.
    ``recovered`` has the IDs of those that only the project's own copies still had, and
    ``different`` those that the design has with other pins, pads or holes than KiCad's library,
    so that its own version was taken. A library of the user that ``stays`` where it is in the
    project only gets the parts that it lacks. ``found`` names those of them that had a file
    elsewhere in the project's folder.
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
    different: tuple[str, ...] = ()
    found: tuple[str, ...] = ()
    registered: Path | None = None
    stays: bool = False

    @property
    def copied(self) -> int:
        """How many parts the seal brings into the project, or brings up to date there."""
        if self.stays:
            return len(self.recovered) + len(self.found)
        return self.used if self.changed else 0

    @property
    def copied_from(self) -> tuple[Path, ...]:
        """The files that a part comes from. The design's own versions come from none."""
        own = {part.partition(":")[2] for part in self.different}
        return self.origins if len(own) < self.used else ()


@dataclass
class TableEdit:
    """Rows to register and remove in one project library table."""

    path: Path
    rows: dict[str, NewRow] = field(default_factory=dict)
    removed: set[str] = field(default_factory=set)

    def apply(self, text: str | None) -> str | None:
        """The edited table, or None when it can stay as it is."""
        edited = text
        if edited is not None and self.removed:
            edited = remove_rows(edited, self.path.name, self.removed)
        if self.rows:
            edited = set_rows(edited, self.path.name, dict(sorted(self.rows.items())))
        return edited if edited != text else None

    def write(self, plan: OperationPlan, description: str) -> None:
        """Plan the edited table, unless it can stay as it is."""
        edited = self.apply(plan.read_text(self.path) if self.path.is_file() else None)
        if edited is not None:
            plan.write(self.path, edited, description)


@dataclass
class SealSources:
    """What to do with every used library of one kind."""

    table: TableEdit
    left_out: list[str] = field(default_factory=list)
    edited: Mapping[str, list[str]] = field(default_factory=dict)
    owned: list[UsedLibrary] = field(default_factory=list)
    groups: dict[str, SealGroup] = field(default_factory=dict)
    renamed: dict[str, str] = field(default_factory=dict)

    def offer(self, nickname: str) -> None:
        """Show a library in KiCad's chooser, because it has parts that no other library has."""
        self.table.rows[nickname] = replace(self.table.rows[nickname], hidden=False)


def project_uri(project_dir: Path, path: Path) -> str:
    """A table or model path that still works after the project folder moves."""
    resolved = path.resolve()
    if not resolved.is_relative_to(project_dir):
        raise WorkflowError(f"project library is outside the project: {path}")
    return f"{PROJECT_PREFIX}{ProjectFiles(project_dir).spelled(resolved)}"


def works_elsewhere(setup: KicadSetup, written: str) -> bool:
    """Whether a table path leads to the same place in a copy of the project."""
    try:
        ProjectFiles(setup.project_dir, setup.text_variables).find_written(written)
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
        self.installed = InstalledLibraries(setup, kind, self.visible, plan.read_text)
        self.rows = project_rows(setup, table_name=kind.table_name)
        listed = [(row.entry.nickname, row.path) for row in self.rows if row.path is not None]
        listed += [(name, library.path) for name, library in self.visible.libraries.items()]
        self._places = [(name, path.resolve(), _identity(path)) for name, path in listed]
        self.claimed: list[Path] = []
        self.unregistered: dict[Path, str] = {}

    def row(self, nickname: str) -> TableRow | None:
        """The project's own enabled row for a nickname, if it has one.

        Some tables have the same row twice. KiCad takes the last one.
        """
        rows = [row for row in self.rows if row.entry.nickname == nickname and row.entry.enabled]
        if len({(row.path or row.entry.uri, row.entry.library_type) for row in rows}) > 1:
            places = ", ".join(row.entry.uri for row in rows)
            raise WorkflowError(
                f"{nickname} is registered more than once in {self.kind.table_name}, with "
                f"different paths: {places}; remove the wrong one in KiCad under Preferences > "
                f"Manage {self.kind.part.capitalize()} Libraries..."
            )
        return rows[-1] if rows else None

    def leads_out(self, row: TableRow | None) -> bool:
        """Whether a row of the project's own table can only work on some computers."""
        if row is None or row.entry.library_type == TABLE_TYPE:
            return False
        if row.path is None or not row.path.is_absolute():
            return True
        return not row.path.resolve().is_relative_to(self.project_dir)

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
        elif nickname.startswith(self.setup.prefix) and is_terrarium_managed(entry):
            case = SourceCase.SEALED
        else:
            case = SourceCase.OWNED
        return UsedLibrary(nickname, case, seen.path, entry, row)

    def comes_with_kicad(
        self, nickname: str, names: Collection[str], stock: StockLibraries
    ) -> bool:
        """Whether everybody who has this version of KiCad has the used parts already."""
        library = self.installed.original(nickname)
        return library is not None and stock.always_has(self.kind.stock, library, names)

    def _unregistered(self, nickname: str) -> Path | None:
        """The project's only library with this name, which no table mentions."""
        found = self.kind.named(nickname, self.project_dir)
        if len(found) > 1:
            places = ", ".join(path.relative_to(self.project_dir).as_posix() for path in found)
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

    @property
    def way_out(self) -> str:
        """What helps if a name is taken, as long as the copies have no other one yet."""
        return "" if self.setup.own_prefix else "; --name gives the copies another one"

    def _taken(self, nickname: str, where: str) -> WorkflowError:
        """The refusal of a name that belongs to somebody else's library."""
        return WorkflowError(f"{nickname}: this reserved name is already {where}{self.way_out}")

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
                raise self._taken(nickname, f"used by a {self.kind.noun} that kt doesn't manage")
            refuse_link(row.path, self.project_dir)
            return row.path, row.entry
        if any(row.entry.nickname == nickname for row in self.rows):
            raise WorkflowError(
                f"{nickname} is switched off in {self.kind.table_name}; "
                "switch it on or remove its row, then try again"
            )
        if nickname in self.visible.libraries:
            raise self._taken(nickname, "in use outside the project's own table")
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
        prefix = self.setup.prefix
        named = used.nickname.startswith(prefix) and used.case in {
            SourceCase.SEALED,
            SourceCase.MISSING,
        }
        nickname = used.nickname if named else terrarium_library_nickname(prefix, used.nickname)
        file = named_after(used.nickname) + self.kind.suffix
        default = self.project_dir / self.kind.sealed_folder / file
        destination, entry = self.claim(nickname, default)
        return nickname, destination, entry

    def everybody_has(self, used: UsedLibrary) -> bool:
        """Whether every KiCad offers the original of a sealed library in its chooser.

        Then the copy can be hidden there. One of the user's own library can't, because
        for everybody else it is the only one.
        """
        library = self.installed.original(used.nickname)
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
        and works_elsewhere(tables.setup, row.entry.uri)
    ):
        return
    described = used.entry.description if used.entry is not None else ""
    result.table.rows[used.nickname] = NewRow(
        project_uri(tables.project_dir, used.path),
        described
        or f"Project-local {tables.kind.noun}; portable registration maintained by kicad-terrarium",
        hidden=used.entry is not None and used.entry.hidden,
    )


def _add_to_group(
    tables: SourceTables, used: UsedLibrary, result: SealSources, *, stays: bool
) -> None:
    """Send a library kt has to copy or rebuild to its managed counterpart.

    Its row ``stays`` in the table if something else needs it.
    """
    nickname, destination, entry = tables.target(used)
    if nickname != used.nickname:
        result.renamed[used.nickname] = nickname
    group = result.groups.get(nickname)
    if group is None:
        for other in result.groups.values():
            if other.destination == destination:
                raise WorkflowError(
                    f"{nickname} and {other.nickname} would both be {destination.name}; rename one "
                    "of the two libraries in KiCad"
                )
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
        raise WorkflowError(
            f"two different libraries would both be called {nickname} here{tables.way_out}"
        )
    group.members.append(used)
    group.edited += result.edited.get(used.nickname, [])
    if not stays and (
        used.case is SourceCase.PROJECT_ROW
        or (used.case is SourceCase.MISSING and tables.leads_out(used.row))
    ):
        group.dropped.append(used.nickname)
        result.table.removed.add(used.nickname)


def plan_sources(
    tables: SourceTables,
    wanted: Mapping[str, Collection[str]],
    stock: StockLibraries | None = None,
    documents: Collection[str] = (),
    drifted: Collection[str] = (),
    needed: Collection[str] = (),
) -> SealSources:
    """Decide what sealing does with every used library.

    ``wanted`` holds the used parts of each library. With ``stock``, the libraries that
    KiCad itself ships stay where they are, unless one of these parts was changed here; see
    ``InstalledLibraries.edited``, which also explains ``documents``. Those in ``drifted``
    don't stay either, because the design has another version of one of their parts. Those that are
    ``needed`` keep their rows, because another project in the folder uses them, for example.
    """
    table = tables.project_dir / tables.kind.table_name
    if wanted and table.is_file() and not table.resolve().is_relative_to(tables.project_dir):
        raise WorkflowError(f"project {table.name} resolves outside the project")
    edited = tables.installed.edited(wanted, stock, documents) if stock is not None else {}
    result = SealSources(TableEdit(table), edited=edited)
    for nickname, names in wanted.items():
        validate_library_nickname(nickname)
        if (
            stock is not None
            and nickname not in result.edited
            and nickname not in drifted
            and tables.comes_with_kicad(nickname, names, stock)
        ):
            result.left_out.append(nickname)
            continue
        used = tables.classify(nickname)
        if used.case in {SourceCase.OWNED, SourceCase.UNREGISTERED}:
            _keep_owned(tables, used, result)
        else:
            _add_to_group(tables, used, result, stays=nickname in needed)
    for group in result.groups.values():
        group.other_users = tables.other_users(
            group.destination, ignoring={group.nickname, *result.table.removed}
        )
        result.table.rows[group.nickname] = NewRow(
            project_uri(tables.project_dir, group.destination),
            group.description or managed_description(tables.kind.sealed_mode, set(group.sources)),
            hidden=group.hidden,
        )
    return result
