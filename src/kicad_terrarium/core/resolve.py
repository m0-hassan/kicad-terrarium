"""Find the libraries that a project's and the user's library tables point to."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from kicad_terrarium.core.io import content_digest, read_utf8
from kicad_terrarium.core.kicad import KicadSetup, unresolved_variables
from kicad_terrarium.core.models import (
    Diagnostic,
    DiagnosticLevel,
    LibraryEntry,
    ResolutionResult,
    ResolvedLibrary,
    TableRow,
    TableScope,
)
from kicad_terrarium.core.tables import (
    KICAD_TYPE,
    TABLE_TYPE,
    TableError,
    parse_library_entries,
)


def project_rows(setup: KicadSetup, *, table_name: str) -> list[TableRow]:
    """Every row of the project's own table in order, including disabled ones."""
    table = setup.project_dir / table_name
    if not table.is_file():
        return []
    try:
        entries = parse_library_entries(read_utf8(table), table_name)
    except TableError as error:
        raise TableError(f"{table_name}: {error}") from error
    return [_located(setup, entry, setup.project_dir) for entry in entries]


def _located(setup: KicadSetup, entry: LibraryEntry, base_dir: Path) -> TableRow:
    path = setup.expand(entry.uri, base_dir)
    return TableRow(entry, None if unresolved_variables(path) else path)


@dataclass
class _TableReader:
    """Reads one table and those nested in it, noting every file it opened."""

    setup: KicadSetup
    table_name: str
    inputs: dict[Path, str | None] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    seen: set[Path] = field(default_factory=set)

    def note(self, level: DiagnosticLevel, code: str, message: str, path: Path) -> None:
        self.diagnostics.append(Diagnostic(level, message, path, code))

    def rows(self, table: Path, scope: TableScope) -> Iterator[tuple[LibraryEntry, Path]]:
        """Library rows in KiCad's order, each with the table it is written in."""
        canonical = table.resolve()
        if canonical in self.seen:
            self.note("warning", "table-cycle", f"library-table cycle ignored: {table}", table)
            return
        self.seen.add(canonical)
        try:
            data = table.read_bytes()
            self.inputs[table.absolute()] = content_digest(data)
            entries = parse_library_entries(data.decode("utf-8"), self.table_name, scope=scope)
        except (OSError, ValueError) as error:
            self.note("error", "invalid-table", f"cannot read {table}: {error}", table)
            return
        for entry in entries:
            if entry.library_type != TABLE_TYPE:
                yield entry, table
            elif entry.enabled:
                yield from self._nested(entry, table, scope)

    def _nested(
        self, entry: LibraryEntry, table: Path, scope: TableScope
    ) -> Iterator[tuple[LibraryEntry, Path]]:
        path = self.setup.expand(entry.uri, table.parent)
        unknown = unresolved_variables(path)
        if unknown:
            message = f"{entry.nickname}: {_undefined(unknown)}"
            self.note("warning", "unresolved-variable", message, table)
        elif not path.is_file():
            self.note("warning", "missing-table", f"nested table does not exist: {path}", path)
        else:
            yield from self.rows(path, "project" if scope == "project" else "nested")

    def _why_not(self, entry: LibraryEntry) -> str:
        if entry.library_type != "Legacy":
            return "which isn't stored in files kt can copy"
        part = "Symbol" if self.table_name == "sym-lib-table" else "Footprint"
        return (
            "an old format; convert it in KiCad first, with Migrate Libraries under "
            f"Preferences > Manage {part} Libraries..."
        )

    def outcome(self, entry: LibraryEntry, table: Path) -> ResolvedLibrary | Diagnostic:
        """The library behind a row, or why KiCad or kt can't use it."""
        path = self.setup.expand(entry.uri, table.parent)
        unknown = unresolved_variables(path)
        place = f"{table} registers {entry.nickname}"
        if not entry.enabled:
            return Diagnostic("warning", f"{place}, but it is switched off", table, "disabled")
        if entry.library_type != KICAD_TYPE:
            message = f"{place} as type {entry.library_type!r}, {self._why_not(entry)}"
            return Diagnostic("warning", message, table, "unsupported-library-type")
        if unknown:
            message = f"{place} at {entry.uri}, but {_undefined(unknown)}"
            return Diagnostic("warning", message, table, "unresolved-variable")
        if not path.exists():
            message = f"{place} at {path}, which doesn't exist"
            return Diagnostic("warning", message, table, "missing-library")
        return ResolvedLibrary(entry, path)


def _undefined(names: list[str]) -> str:
    listed = ", ".join(f"${{{name}}}" for name in names)
    return f"the path variable {listed} isn't defined on this computer"


def resolve_library_details(
    setup: KicadSetup, *, table_name: str = "sym-lib-table"
) -> ResolutionResult:
    """Every library the project can use, with a reason for each unusable one.

    The last row of a nickname wins, and the project's rows beat the user's.

    A project row counts even when it is switched off or broken: KiCad doesn't
    look in the global table then, and neither may kt.
    """
    reader = _TableReader(setup, table_name)
    reader.inputs.update(setup.inputs)
    outcomes: dict[str, ResolvedLibrary | Diagnostic] = {}
    rows: dict[str, TableRow] = {}
    tables: list[tuple[Path, TableScope]] = []
    if setup.settings is not None:
        tables.append((setup.settings / table_name, "global"))
    tables.append((setup.project_dir / table_name, "project"))
    for table, scope in tables:
        if not table.is_file():
            reader.inputs[table.absolute()] = None
            continue
        for entry, place in reader.rows(table, scope):
            outcomes[entry.nickname] = reader.outcome(entry, place)
            rows[entry.nickname] = _located(setup, entry, place.parent)
    libraries = {name: item for name, item in outcomes.items() if isinstance(item, ResolvedLibrary)}
    problems = {name: item for name, item in outcomes.items() if isinstance(item, Diagnostic)}
    return ResolutionResult(
        libraries, [*reader.diagnostics, *problems.values()], reader.inputs, problems, rows
    )
