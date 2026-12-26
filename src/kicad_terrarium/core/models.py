"""Domain objects shared by project, library, and mutation workflows."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Literal


@dataclass(frozen=True, order=True)
class SymbolId:
    """A KiCad symbol's stable ``library:name`` identity. One from a script may have no library."""

    library: str
    name: str

    @classmethod
    def parse(cls, value: str) -> SymbolId:
        library, separator, name = value.partition(":")
        if not separator:
            raise ValueError(f"the symbol {value!r} doesn't say which library it is from")
        if not library or not name:
            raise ValueError(f"invalid symbol ID: {value!r}")
        return cls(library, name)

    def __str__(self) -> str:
        return f"{self.library}:{self.name}" if self.library else self.name


@dataclass(frozen=True, order=True)
class FootprintId:
    """A KiCad footprint's stable ``library:name`` identity."""

    library: str
    name: str

    @classmethod
    def parse(cls, value: str) -> FootprintId:
        library, separator, name = value.partition(":")
        if not separator:
            raise ValueError(f"the footprint {value!r} doesn't say which library it is from")
        if not library or name in {"", ".", ".."} or "/" in name or "\\" in name:
            raise ValueError(f"the footprint {value!r} is no name that KiCad can look up")
        return cls(library, name)

    def __str__(self) -> str:
        return f"{self.library}:{self.name}" if self.library else self.name


def by_library(ids: Iterable[str]) -> dict[str, set[str]]:
    """The names in some ``library:name`` identities, sorted by their library."""
    found: dict[str, set[str]] = {}
    for library, _colon, name in (value.partition(":") for value in ids):
        found.setdefault(library, set()).add(name)
    return dict(sorted(found.items()))


TableScope = Literal["project", "global", "nested"]


@dataclass(frozen=True)
class LibraryEntry:
    """One parsed symbol- or footprint-library table entry."""

    nickname: str
    library_type: str
    uri: str
    scope: TableScope = "project"
    enabled: bool = True
    hidden: bool = False
    description: str = ""


@dataclass(frozen=True)
class TableRow:
    """One row of a library table, enabled or not.

    ``path`` is the expanded location with links not followed. It is None while
    the row uses a path variable that isn't defined.
    """

    entry: LibraryEntry
    path: Path | None


@dataclass(frozen=True)
class ResolvedLibrary:
    """A library entry paired with the local path Terrarium resolved."""

    entry: LibraryEntry
    path: Path


DiagnosticLevel = Literal["error", "warning", "question", "note"]


class Level(str, Enum):
    """How much of a project has to travel with it."""

    PORTABLE = "portable"
    SEALED = "sealed"


DEFAULT_LEVEL = Level.PORTABLE


@dataclass(frozen=True)
class Diagnostic:
    """A user-facing fact that carries stable severity and optional context.

    A question is what kt can't decide itself, so it never counts as something wrong.
    ``row`` and ``name`` let a list say things once: findings with the same code and row, such
    as ``symbols``, share a line with all of their names.
    """

    level: DiagnosticLevel
    message: str
    path: Path | None = None
    code: str | None = None
    row: str = ""
    name: str = ""


@dataclass
class ResolutionResult:
    """Resolved libraries plus every unsupported or unavailable entry.

    ``problems`` says, by nickname, why a registered library can't be used. ``rows``
    holds the row that decides about each nickname, whether or not it can be used.
    ``inputs`` maps each table and settings file that was read to its digest, so
    a write planned from this result can tell when it is out of date.
    """

    libraries: dict[str, ResolvedLibrary] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    inputs: dict[Path, str | None] = field(default_factory=dict)
    problems: dict[str, Diagnostic] = field(default_factory=dict)
    rows: dict[str, TableRow] = field(default_factory=dict)


@dataclass(frozen=True)
class PlacedSymbol:
    """The project-relevant fields of one placed schematic symbol.

    ``definition`` names its copy in the schematic's own ``lib_symbols``, which
    has a different name once a placement was edited away from its library.
    ``unit`` says which part of a symbol this is that is drawn in several.
    ``remapped`` is true when the placement itself chooses or edits a KiCad 11 pin map.
    ``fields`` has everything written on the part, by the field's name in lower case.
    """

    reference: str
    symbol_id: SymbolId
    value: str = ""
    footprint: str = ""
    on_board: bool = True
    dnp: bool = False
    definition: str = ""
    unit: int = 1
    remapped: bool = False
    fields: Mapping[str, str] = field(default_factory=dict, compare=False)
