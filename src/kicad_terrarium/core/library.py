"""Discover packed, unpacked, and nested vault symbol libraries."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from kicad_terrarium.core.extract import (
    SymbolConflictError,
    SymbolDefinition,
    symbol_definitions,
)
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.kicad import OLDEST_SUPPORTED, KicadSetup, KicadVersion, find_setup
from kicad_terrarium.core.managed import (
    TERRARIUM_LIBRARY_DIRECTORY,
    prefix_in,
    terrarium_library_nickname,
)
from kicad_terrarium.core.models import Diagnostic, SymbolId
from kicad_terrarium.core.portable import existing_spelling
from kicad_terrarium.core.project import (
    ProjectError,
    find_root,
    locate_root,
    own_entries,
    placed_ids,
    project_files,
    read_sheet_tree,
)
from kicad_terrarium.core.resolve import resolve_library_details
from kicad_terrarium.core.tables import validate_library_nickname


@dataclass(frozen=True)
class LibrarySource:
    """One logical KiCad library, backed by one packed file or many files.

    ``used_in`` is the root sheet of the project that led to a library outside its folder.
    """

    nickname: str
    files: tuple[Path, ...]
    group: tuple[str, ...] = ()
    unpacked: bool = False
    used_in: Path | None = None

    @property
    def label(self) -> str:
        return " / ".join((*self.group, self.nickname))

    @property
    def selector(self) -> str:
        """Unambiguous slash-delimited name accepted by --from-library."""
        return "/".join((*self.group, self.nickname))

    @property
    def folders(self) -> tuple[str, ...]:
        """The folders that belong to the library's name when a part of it is copied.

        kt's own folder in a project isn't one, so a part from a sealed project gets the name
        that its library had before.
        """
        sealed = self.group[:1] == (TERRARIUM_LIBRARY_DIRECTORY.name,)
        return self.group[1:] if sealed else self.group

    def nickname_in(self, project_dir: Path) -> str:
        """What the library is called in a project that takes a part from it."""
        return terrarium_library_nickname(prefix_in(project_dir), self.nickname, *self.folders)


@dataclass(frozen=True)
class SymbolSource:
    symbol: str
    library: LibrarySource


def _project_folder(source: Path) -> Path | None:
    """The project that a path stands for, or None for a plain library or vault."""
    if source.is_file() and source.suffix in {".kicad_sch", ".kicad_pro"}:
        return source.parent
    return source if source.is_dir() and project_files(source) else None


def symbol_files(folder: Path) -> tuple[Path, ...]:
    """The files of an unpacked library. Like KiCad, this skips subfolders.

    macOS leaves ``._*`` files with file metadata on some disks. They aren't
    libraries, whatever their ending says.
    """
    return tuple(
        sorted(
            path
            for path in folder.glob("*.kicad_sym")
            if path.is_file() and not path.name.startswith("._")
        )
    )


def _library_at(path: Path, group: tuple[str, ...] = ()) -> LibrarySource:
    unpacked = path.suffix == ".kicad_symdir"
    return LibrarySource(
        validate_library_nickname(path.stem),
        symbol_files(path) if unpacked else (path,),
        group,
        unpacked=unpacked,
    )


def registered_library(nickname: str, path: Path) -> LibrarySource:
    """What a row of a library table points to: one file, or a folder with a file per symbol."""
    unpacked = path.is_dir()
    return LibrarySource(nickname, symbol_files(path) if unpacked else (path,), unpacked=unpacked)


def _library_paths(folder: Path) -> list[Path]:
    """Packed and unpacked libraries below a vault folder, leaving out hidden ones."""
    found: list[Path] = []
    for path in sorted(folder.iterdir()):
        if path.name.startswith("."):
            continue
        if path.is_dir() and path.suffix != ".kicad_symdir":
            if not path.is_symlink():
                found += _library_paths(path)
        elif path.suffix in {".kicad_sym", ".kicad_symdir"}:
            found.append(path)
    return found


def check_vault(path: Path) -> None:
    """Raise when ``path`` can't be a vault that kt reads from and adds to."""
    if path.suffix == ".kicad_symdir":
        raise ValueError(
            f"kt can't add parts to an unpacked library like {path.name}; "
            "use a .kicad_sym file or an ordinary folder as the vault"
        )
    if path.suffix == ".pretty":
        raise ValueError(
            f"{path.name} only has footprints; use a .kicad_sym file or an ordinary folder as the "
            "vault, and kt keeps the footprints of its parts beside them"
        )
    if path.suffix != ".kicad_sym":
        if path.is_file():
            raise ValueError(f"{path} isn't a symbol library; use a .kicad_sym file or a folder")
        return
    validate_library_nickname(path.stem)
    if path.is_dir():
        raise ValueError(f"{path} is a folder, but its name ends with .kicad_sym")
    if path.exists():
        try:
            source_definitions(_library_at(path))
        except (OSError, ValueError) as error:
            raise ValueError(f"cannot use {path} as the vault: {error}") from error


def discover_libraries(
    source: Path, problems: list[Diagnostic] | None = None
) -> list[LibrarySource]:
    """Discover a file, an unpacked library, or a folder of sub-libraries.

    An ordinary directory is a vault hierarchy. Each packed ``.kicad_sym`` is
    a logical library; each ``.kicad_symdir`` is one unpacked logical library.
    A project offers what is in its ``library`` folder and in its library table.
    One library that can't be used raises, unless ``problems`` collects it.
    """
    project = _project_folder(source)
    if project is None:
        return _libraries_below(source, problems)
    folder = existing_spelling(project, project / "library")
    found = _libraries_below(folder, problems) if folder.is_dir() else []
    found += _registered_libraries(project.resolve(), problems)
    return found or _collect(own_entries(project), project, problems)


def _registered_libraries(project: Path, problems: list[Diagnostic] | None) -> list[LibrarySource]:
    """Libraries of a project's own table that it keeps outside ``library``."""
    setup = KicadSetup(project, KicadVersion(OLDEST_SUPPORTED), None, project)
    resolved = resolve_library_details(setup)
    for diagnostic in resolved.diagnostics:
        if diagnostic.level != "error":
            continue
        if problems is None:
            raise ValueError(diagnostic.message)
        problems.append(diagnostic)
    paths = {library.path.resolve() for library in resolved.libraries.values()}
    folder = existing_spelling(project, project / "library")
    return [
        _library_at(path, path.relative_to(project).parts[:-1])
        for path in sorted(paths)
        if path.is_relative_to(project)
        and not path.is_relative_to(folder)
        and path.suffix in {".kicad_sym", ".kicad_symdir"}
    ]


def _libraries_below(target: Path, problems: list[Diagnostic] | None) -> list[LibrarySource]:
    """A single library, or every library in a folder and its subfolders."""
    if target.is_file():
        return [_library_at(target)] if target.suffix == ".kicad_sym" else []
    if not target.is_dir():
        return []
    if target.suffix == ".kicad_symdir":
        return [_library_at(target)]
    return _collect(_library_paths(target), target, problems)


def _collect(
    paths: Iterable[Path], base: Path, problems: list[Diagnostic] | None
) -> list[LibrarySource]:
    """The libraries among some paths, each grouped by its folders below ``base``."""
    found = [path for path in paths if path.suffix in {".kicad_sym", ".kicad_symdir"}]
    unpacked = {path for path in found if path.suffix == ".kicad_symdir"}
    libraries: list[LibrarySource] = []
    for path in sorted(found, key=lambda item: (item.is_file(), item)):
        if unpacked.intersection(path.parents):
            continue
        try:
            libraries.append(_library_at(path, path.relative_to(base).parts[:-1]))
        except ValueError as error:
            if problems is None:
                raise
            problems.append(
                Diagnostic("warning", f"skipped {path.name}: {error}", path, "skipped-library")
            )
    return libraries


def source_definitions(
    source: LibrarySource,
    read_text: Callable[[Path], str] = read_utf8,
) -> dict[str, SymbolDefinition]:
    """Merge the definitions of a logical library, rejecting conflicts.

    Each file of an unpacked library has its own format version, so every
    definition keeps the version of the file it came from.
    """
    merged: dict[str, SymbolDefinition] = {}
    for file in source.files:
        try:
            definitions = symbol_definitions(read_text(file), file)
        except UnicodeError as error:
            raise ValueError(f"{file.name} isn't a text file") from error
        except ValueError as error:
            raise type(error)(f"{file.name}: {error}") from error
        for name, definition in definitions.items():
            if name in merged and not merged[name].same_as(definition):
                raise SymbolConflictError(
                    f"{source.label} has conflicting definitions for symbol {name!r}"
                )
            merged.setdefault(name, definition)
    return merged


def read_libraries(
    source: Path, problems: list[Diagnostic] | None = None, *, library: str | None = None
) -> Iterator[tuple[LibrarySource, dict[str, SymbolDefinition]]]:
    """Each library below ``source`` with its symbols, optionally only one library.

    Like ``discover_libraries``, a broken library raises unless ``problems``
    collects it, so one bad file doesn't hide a whole vault.
    """
    candidates = discover_libraries(source, problems)
    if library is not None:
        selector = library.replace("\\", "/").strip("/")
        exact = [item for item in candidates if item.selector == selector]
        candidates = exact or [item for item in candidates if item.nickname == selector]
    for candidate in candidates:
        try:
            yield candidate, source_definitions(candidate)
        except (OSError, ValueError) as error:
            if problems is None:
                raise
            message = f"skipped {candidate.label}: {error}"
            problems.append(Diagnostic("warning", message, candidate.files[0], "skipped-library"))


def find_symbol_sources(
    source: Path,
    symbol: str,
    problems: list[Diagnostic] | None = None,
    *,
    library: str | None = None,
) -> list[SymbolSource]:
    """Every matching definition; callers must resolve ambiguity explicitly."""
    return [
        SymbolSource(symbol, candidate)
        for candidate, definitions in read_libraries(source, problems, library=library)
        if symbol in definitions
    ]


def _borrowed(source: Path, symbol: str, library: str | None) -> tuple[list[SymbolSource], str]:
    """Where the design of a project takes a symbol from, if the project doesn't have it itself.

    These are the user's own libraries, which KiCad finds through the library tables. The second
    result says why one of them can't be found.
    """
    if _project_folder(source) is None:
        return [], ""
    try:
        sheet = locate_root(find_root(source))
    except ProjectError as error:
        return [], f"; {error}"
    ids = placed_ids(read_sheet_tree(sheet).sheets)
    placed = {SymbolId.parse(item) for item in ids if ":" in item}
    used = {
        item.library for item in placed if item.name == symbol and library in {None, item.library}
    }
    resolved = resolve_library_details(find_setup(sheet))
    known, problems = resolved.libraries, resolved.problems
    places = [
        replace(registered_library(name, known[name].path), used_in=sheet)
        for name in sorted(used & known.keys())
    ]
    found = [SymbolSource(symbol, item) for item in places if symbol in source_definitions(item)]
    reasons = [
        problems[name].message if name in problems else f"{name} isn't registered in KiCad here"
        for name in sorted(used - known.keys())
    ]
    return found, "; ".join(["", *reasons])


def choose_source(
    source: Path,
    symbol: str,
    library: str | None = None,
    problems: list[Diagnostic] | None = None,
) -> SymbolSource:
    """The one place a symbol comes from. Raises when there is none or more than one.

    A project offers its own libraries first, and then the parts that its design borrows.
    """
    skipped = problems if problems is not None else []
    matches = find_symbol_sources(source, symbol, skipped, library=library)
    reason = ""
    if not matches:
        matches, reason = _borrowed(source, symbol, library)
    if not matches:
        qualifier = f" in library {library!r}" if library else ""
        raise ValueError(f"symbol {symbol!r} was not found{qualifier} under {source}{reason}")
    if len(matches) > 1:
        choices = ", ".join(match.library.selector for match in matches)
        raise ValueError(f"symbol {symbol!r} is ambiguous ({choices}); choose one of the libraries")
    return matches[0]
