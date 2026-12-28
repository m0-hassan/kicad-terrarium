"""Deep verification of Terrarium's source-level self-containment promise.

Everything is read the way KiCad reads it on another computer. Whatever kt can't
read, or KiCad would refuse, is an error here rather than something to skip.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from kicad_terrarium.core.discover import (
    cached_symbols,
    footprint_words,
    parts_by_field,
    placed_symbols,
)
from kicad_terrarium.core.extract import (
    InheritanceError,
    SymbolDefinition,
    extends_closure,
    symbol_definitions,
)
from kicad_terrarium.core.footprints import (
    board_footprint_ids,
    board_models,
    embedded_files,
    is_embedded_model_path,
    linked_library,
    model_words,
    read_board,
)
from kicad_terrarium.core.formats import (
    BOARD_VERSIONS,
    SYMBOL_LIBRARY_VERSIONS,
    check_board,
    check_symbols,
    kicad_for_schematic,
    kicad_needed,
    read_module,
)
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.kicad import OLDEST_SUPPORTED, find_setup
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS, LibraryKind
from kicad_terrarium.core.matching import number_order, shortened
from kicad_terrarium.core.model_files import ModelChecker
from kicad_terrarium.core.models import (
    DEFAULT_LEVEL,
    Diagnostic,
    DiagnosticLevel,
    FootprintId,
    Level,
    LibraryEntry,
    SymbolId,
    by_library,
)
from kicad_terrarium.core.portable import PathError, ProjectFiles, repository_of
from kicad_terrarium.core.project import (
    drawing_sheets,
    placed_ids,
    project_file_of,
    read_sheet_tree,
    root_to_check,
    text_variables,
    with_every_use,
)
from kicad_terrarium.core.sexpr import Node
from kicad_terrarium.core.stock import stock_libraries, stock_name
from kicad_terrarium.core.tables import (
    KICAD_TYPE,
    TABLE_TYPE,
    parse_library_entries,
    validate_library_nickname,
)

_KICADS_FOLDER = re.compile(r"\$[{(]KICAD\d*_(?:SYMBOL|TEMPLATE)_DIR[})]/")


@dataclass
class VerificationReport:
    """The complete, stable set of facts found by a verification pass.

    ``undrawn_models`` are the 3D models that KiCad's own parts name and KiCad doesn't have.
    ``gone_sheets`` says which top-level sheets the project file lists, although they don't exist.
    """

    diagnostics: list[Diagnostic] = field(default_factory=list)
    libraries: int = 0
    symbols: int = 0
    footprint_libraries: int = 0
    footprints: int = 0
    model_files: int = 0
    undrawn_models: tuple[str, ...] = ()
    gone_sheets: tuple[str, ...] = ()
    level: Level = DEFAULT_LEVEL
    stock_libraries: int = 0
    stock_release: str | None = None

    @property
    def ok(self) -> bool:
        return not any(item.level == "error" for item in self.diagnostics)

    @property
    def stopped(self) -> str | None:
        """Why the project couldn't be checked at all, if it couldn't."""
        reasons = (item.message for item in self.diagnostics if item.code == "invalid-project")
        return next(reasons, None)


@dataclass(frozen=True)
class _Row:
    entry: LibraryEntry
    table: Path


class _Verifier:
    """One pass over one project. Each check reports what it finds and carries on."""

    def __init__(self, root: Path, report: VerificationReport) -> None:
        self.portable = report.level is Level.PORTABLE
        self.root = root
        self.project_file = project_file_of(root)
        self.report = report
        folder = root.parent
        self.files = ProjectFiles(folder, text_variables(self.project_file), repository_of(folder))
        self.folders: dict[str, Path] = {}
        self.kicad = OLDEST_SUPPORTED

    def note(
        self,
        code: str,
        message: str,
        path: Path | None,
        level: DiagnosticLevel = "error",
        *,
        row: str = "",
        name: str = "",
    ) -> None:
        found = Diagnostic(level, message, path, code, row, name)
        if found not in self.report.diagnostics:
            self.report.diagnostics.append(found)

    def run(self) -> None:
        tree = read_sheet_tree(self.root)
        self.report.diagnostics += tree.problems
        self.report.gone_sheets = tuple(tree.gone)
        self.places = tree.places
        sheets = [sheet for sheet in tree.sheets if self._is_readable_format(sheet)]
        texts = with_every_use(tree, {sheet: read_utf8(sheet) for sheet in sheets})
        self.models = ModelChecker(self.files, find_setup(self.root), self.kicad)
        symbols = self._valid_ids(placed_ids(sheets), SymbolId.parse, "invalid-symbol-id", {})
        self._check_symbols(symbols)
        self._check_copies(texts)
        self._check_other_files(texts)
        words = [word.text for text in texts.values() for word in footprint_words(text)]
        board = self._board()
        placed: list[tuple[Node, dict[str, bool]]] = []
        if board is not None:
            words += board_footprint_ids(board)
            placed = list(board_models(read_board(board)))
        owners = parts_by_field(texts, "footprint", self.places)
        self._check_footprints(
            self._valid_ids(words, FootprintId.parse, "invalid-footprint-id", owners)
        )
        self._check_board_models(placed)
        self._note_outside_folder([*tree.outside, *self.files.outside])
        self.report.diagnostics += self.models.notes(self.project_file)
        self.report.model_files = len(self.models.found)
        self.report.undrawn_models = tuple(sorted(self.models.undrawn))

    def _note_outside_folder(self, written: list[str]) -> None:
        """Files beside the project folder, which a clone of the repository brings along."""
        names = list(dict.fromkeys(written))
        if names:
            one = len(names) == 1
            self.note(
                "outside-folder",
                f"{shortened(names)} {'is' if one else 'are'} outside the project folder, in the "
                f"same Git repository. Whoever clones that has {'it' if one else 'them'}, but the "
                "folder alone isn't enough",
                self.root,
                "warning",
            )

    def _is_readable_format(self, sheet: Path) -> bool:
        try:
            self.kicad = max(self.kicad, kicad_for_schematic(read_utf8(sheet)))
        except ValueError as error:
            self.note("unknown-format", f"cannot check {sheet.name}: {error}", sheet)
            return False
        return True

    def _valid_ids(
        self,
        values: Iterable[str],
        read: Callable[[str], SymbolId | FootprintId],
        code: str,
        owners: Mapping[str, list[str]],
    ) -> dict[str, set[str]]:
        """The well-formed ones among some library links, by library."""
        found: list[str] = []
        for value in values:
            try:
                validate_library_nickname(read(value).library)
            except ValueError as error:
                parts = ", ".join(sorted(owners.get(value, []), key=number_order))
                self.note(code, f"{parts}: {error}" if parts else str(error), self.root)
            else:
                found.append(value)
        return by_library(found)

    def _check_copies(self, texts: Mapping[Path, str]) -> None:
        """KiCad draws and connects a part by the copy of its symbol in the same sheet."""
        for sheet, text in texts.items():
            copies = {name for name, _symbol in cached_symbols(text)}
            lost: dict[str, set[str]] = {}
            try:
                for item in placed_symbols(text, self.places.get(sheet, ())):
                    if item.definition not in copies:
                        lost.setdefault(item.definition, set()).add(item.reference)
            except ValueError:
                continue
            for name, parts in sorted(lost.items()):
                self.note(
                    "missing-cache-symbol",
                    f"{sheet.name} has no copy of the symbol {name}, so KiCad can't draw or "
                    f"connect {', '.join(sorted(parts, key=number_order))}",
                    sheet,
                )

    def _find(self, written: str) -> None:
        """Raise unless others find a file that KiCad looks up from the project folder."""
        if not is_embedded_model_path(written) and not _KICADS_FOLDER.match(written):
            self.files.find_written(written, self.files.folder)

    def _check_companion(self, written: str, what: str, code: str, path: Path) -> None:
        """A file that kt doesn't copy, but that others will miss."""
        try:
            self._find(written)
            return
        except PathError:
            problem = "isn't in the project"
        with suppress(PathError):
            self._find(written.replace("\\", "/"))
            problem = "is only found on Windows, because its path has backslashes"
        self.note(code, f"{what} {problem}: {written}", path, "warning")

    def _check_other_files(self, texts: Mapping[Path, str]) -> None:
        for written, parts in parts_by_field(texts, "sim.library", self.places).items():
            what = f"the simulation model of {', '.join(sorted(parts, key=number_order))}"
            self._check_companion(written, what, "external-simulation-model", self.root)
        for written in drawing_sheets(self.project_file):
            code = "external-drawing-sheet"
            self._check_companion(written, "the drawing sheet", code, self.project_file)

    def _board(self) -> str | None:
        """The board's text, or None when the project has none or it can't be used."""
        board = self.project_file.with_suffix(".kicad_pcb")
        names = self.files.names(board.parent)
        if board.name not in names:
            twin = next((name for name in names if name.casefold() == board.name.casefold()), None)
            if twin is not None:
                self.note(
                    "wrong-spelling",
                    f"{twin} has to be spelled {board.name}, like the project; it wasn't checked",
                    board.with_name(twin),
                )
            return None
        try:
            text = read_utf8(self.files.find(board.name))
            check_board(text)
        except PathError as error:
            self.note("external-board", f"the board can't travel: {error}", board)
        except (OSError, ValueError) as error:
            self.note("invalid-board", f"cannot read {board.name}: {error}", board)
        else:
            return text
        return None

    def _rows(self, kind: LibraryKind) -> dict[str, list[_Row]] | None:
        """Rows by nickname in KiCad's order, including those of nested tables."""
        main = self.files.folder / kind.table_name
        rows: dict[str, list[_Row]] = {}
        seen: set[Path] = set()

        def load(table: Path) -> bool:
            if table in seen:
                return True
            seen.add(table)
            try:
                entries = parse_library_entries(read_utf8(table), kind.table_name, kicad=self.kicad)
            except (OSError, ValueError) as error:
                self.note("invalid-table", f"invalid {table.name}: {error}", table)
                return False
            for entry in entries:
                if entry.library_type != TABLE_TYPE:
                    rows.setdefault(entry.nickname, []).append(_Row(entry, table))
                elif entry.enabled:
                    nested = self._registered_path(_Row(entry, table), "nested table", kind)
                    if nested is not None:
                        load(nested)
            return True

        try:
            found = self.files.find(kind.table_name)
        except PathError as error:
            if error.code == "missing-path" and self.portable:
                return {}
            if error.code == "missing-path":
                self.note("missing-project-table", f"project has no {kind.table_name}", main)
            else:
                self.note("external-project-table", f"project {error}", main)
            return None
        return rows if load(found) else None

    def _registered_path(self, row: _Row, noun: str, kind: LibraryKind) -> Path | None:
        """Where a row leads on another computer, or None after reporting why not."""
        name = row.entry.nickname
        try:
            return self.files.find_written(row.entry.uri)
        except PathError as error:
            code, message = error.code, f"{name}: registered {noun}: {error}"
            if code == "missing-path":
                code = "missing-library"
                message = f"{name}: registered {noun} does not exist: {row.entry.uri}"
            self.note(code, message, row.table, row=kind.stock, name=name)
        return None

    def _stock_name(self, rows: dict[str, list[_Row]], name: str) -> str | None:
        """The library of KiCad's own that a used nickname means at the portable level."""
        if not self.portable:
            return None
        found = rows.get(name)
        return stock_name(name, found[-1].entry if found else None)

    def _note_outside(self, kind: LibraryKind, name: str, reason: str) -> None:
        """A library that the project's table doesn't have. It can still be in the project."""
        folder, code = self.files.folder, "external-library"
        if inside := kind.named(name, folder):
            place = " and ".join(path.relative_to(folder).as_posix() for path in inside)
            code = "unlisted-library"
            reason = f"{place} is in the project, but not in its {kind.table_name}"
        self.note(code, f"{name}: {reason}", folder / kind.table_name, row=kind.stock, name=name)

    def _check_stock(self, kind: LibraryKind, library: str, wanted: set[str]) -> None:
        """Parts that every recipient already has, because KiCad ships them."""
        table = self.files.folder / kind.table_name
        stock = stock_libraries(self.kicad)
        if stock is None:
            self.note(
                "unknown-stock-library",
                f"this version of kt has no list of the libraries that come with KiCad "
                f"{self.kicad}, so it can't tell whether {library} is one of them",
                table,
            )
            return
        if not stock.has_library(kind.stock, library):
            reason = "not in the project, and not one of KiCad's own libraries"
            self._note_outside(kind, library, reason)
            return
        self.report.stock_libraries += 1
        self.report.stock_release = stock.newest
        code = f"missing-{kind.part}"
        for name in sorted(wanted):
            span = stock.releases_with(kind.stock, library, name)
            if span is None:
                message = f"{library}: KiCad's own library has no {name}"
                self.note(code, message, table, row=library, name=name)
            elif span[1] != stock.newest:
                self.note(
                    code,
                    f"{library}: {name} is gone from KiCad {stock.newest}; {span[1]} still has it",
                    table,
                )
            elif span[0] != stock.releases[0]:
                self.note(
                    "newer-stock-part",
                    f"{library}: {name} needs KiCad {span[0]} or newer",
                    table,
                    "warning",
                )

    def _library(self, kind: LibraryKind, rows: dict[str, list[_Row]], name: str) -> Path | None:
        """The folder or file of a used library that KiCad would load from the project."""
        table = self.files.folder / kind.table_name
        found = rows.get(name, [])
        if not found:
            self._note_outside(kind, name, "used but not registered in the project")
            return None
        places = {row.entry.uri: row.table for row in found if row.entry.enabled}
        if len(places) > 1:
            listed = (
                f"{uri} in {table.relative_to(self.files.folder)}" for uri, table in places.items()
            )
            self.note(
                "duplicate-registration",
                f"{name}: registered more than once, with different paths: {', '.join(listed)}",
                table,
            )
            return None
        row = found[-1]
        if not row.entry.enabled:
            self.note("disabled-library", f"{name}: used but switched off in the table", row.table)
            return None
        if row.entry.library_type != KICAD_TYPE:
            self.note(
                "unsupported-library-type",
                f"{name}: project {kind.noun} has unsupported type {row.entry.library_type!r}",
                row.table,
            )
            return None
        path = self._registered_path(row, kind.noun, kind)
        if path is None:
            return None
        if kind.is_folder and not path.is_dir():
            self.note("unsupported-library-format", f"{name}: {kind.noun} is not a directory", path)
            return None
        if path.is_file() and path.suffix != kind.suffix:
            self.note(
                "unsupported-library-format",
                f"{name}: expected a {kind.suffix} file or unpacked-library folder, "
                f"found {path.name}",
                path,
            )
            return None
        return path

    def _members(self, folder: Path, suffix: str) -> Iterator[tuple[str, Path]]:
        """The files KiCad reads from a library folder, which it never searches deeper.

        Each comes with its name there, which a link may have changed.
        """
        for name in sorted(self.files.names(folder)):
            if not name.endswith(suffix):
                continue
            try:
                yield name.removesuffix(suffix), self.files.find(name, folder)
            except PathError as error:
                self.note(error.code, f"{folder.name}: {error}", folder / name)

    def _check_library_version(self, version: int, limits: dict[int, int], path: Path) -> None:
        if kicad_needed(version, limits) > self.kicad:
            self.note(
                "newer-library",
                f"{path.name} needs a newer KiCad than the schematic, which still opens in "
                f"KiCad {self.kicad}",
                path,
                "warning",
            )

    def _library_blocks(self, path: Path) -> dict[str, str]:
        files = (
            [member for _name, member in self._members(path, ".kicad_sym")]
            if path.is_dir()
            else [path]
        )
        merged: dict[str, str] = {}
        for source in files:
            definitions: dict[str, SymbolDefinition] = {}
            try:
                text = read_utf8(source)
                definitions = symbol_definitions(text, source)
                check_symbols(text)
            except (OSError, ValueError) as error:
                self.note(
                    "invalid-library", f"cannot read symbol library {source.name}: {error}", source
                )
            for name, item in definitions.items():
                if merged.setdefault(name, item.block) != item.block:
                    self.note(
                        "duplicate-symbol",
                        f"symbol {name!r} has conflicting definitions in {path.name}",
                        source,
                    )
            if definitions:
                version = int(next(iter(definitions.values())).version)
                self._check_library_version(version, SYMBOL_LIBRARY_VERSIONS, source)
        return merged

    def _check_symbols(self, used: dict[str, set[str]]) -> None:
        self.report.libraries = len(used)
        self.report.symbols = sum(map(len, used.values()))
        rows = self._rows(SYMBOLS) if used else None
        if rows is None:
            return
        for name, wanted in used.items():
            stock = self._stock_name(rows, name)
            if stock is not None:
                self._check_stock(SYMBOLS, stock, wanted)
                continue
            path = self._library(SYMBOLS, rows, name)
            if path is None:
                continue
            blocks = self._library_blocks(path)
            try:
                _ordered, missing = extends_closure(wanted, blocks)
            except InheritanceError as error:
                self.note("inheritance-cycle", f"{name}: {error}", path)
                continue
            for symbol in sorted(missing):
                message = f"{name}: the library has no symbol {symbol}"
                self.note("missing-symbol", message, path, row=name, name=symbol)

    def _read_module(self, path: Path) -> Node | None:
        """A footprint file. KiCad drops the whole library when it can't read one."""
        try:
            footprint, version = read_module(read_utf8(path))
        except (OSError, ValueError) as error:
            self.note("invalid-footprint", f"cannot read footprint {path.name}: {error}", path)
            return None
        self._check_library_version(version, BOARD_VERSIONS, path)
        return footprint

    def _check_footprints(self, used: dict[str, set[str]]) -> None:
        self.report.footprint_libraries = len(used)
        self.report.footprints = sum(map(len, used.values()))
        rows = self._rows(FOOTPRINTS) if used else None
        if rows is None:
            return
        for name, wanted in used.items():
            stock = self._stock_name(rows, name)
            if stock is not None:
                self._check_stock(FOOTPRINTS, stock, wanted)
                continue
            folder = self._library(FOOTPRINTS, rows, name)
            if folder is None:
                continue
            self.folders[name] = folder
            for member, path in self._members(folder, ".kicad_mod"):
                footprint = self._read_module(path)
                if footprint is not None and member in wanted:
                    self._check_models(footprint, path, embedded_files(footprint), folder)
            for missing in sorted(wanted):
                try:
                    self.files.find(f"{missing}.kicad_mod", folder)
                except PathError as error:
                    detail = f"the library has no footprint {missing}"
                    if error.code != "missing-path":
                        detail = str(error)
                    self.note(
                        "missing-footprint", f"{name}: {detail}", folder, row=name, name=missing
                    )

    def _check_models(
        self, footprint: Node, owner: Path, embedded: dict[str, bool], library: Path | None
    ) -> None:
        for word in model_words(footprint):
            problem = self.models.check(word.text, owner, embedded, library)
            if problem is not None and problem not in self.report.diagnostics:
                self.report.diagnostics.append(problem)

    def _check_board_models(self, placed: list[tuple[Node, dict[str, bool]]]) -> None:
        path = self.project_file.with_suffix(".kicad_pcb")
        for footprint, embedded in placed:
            library = self.folders.get(linked_library(footprint))
            self._check_models(footprint, path, embedded, library)


def verify_project(root: Path, level: Level = DEFAULT_LEVEL) -> VerificationReport:
    """Verify symbol, footprint, and custom-model source containment.

    ``SEALED`` wants every source inside the project. ``PORTABLE`` also accepts what
    KiCad itself ships in the version the project needs.
    """
    report = VerificationReport(level=level)
    try:
        sheet, report.diagnostics = root_to_check(root)
        _Verifier(sheet, report).run()
    except (OSError, ValueError) as error:
        report.diagnostics.append(
            Diagnostic("error", f"cannot check project: {error}", root, "invalid-project")
        )
    return report
