"""Read-only checks for mechanical schematic, footprint and 3D-model mistakes.

``core.matching`` judges one symbol on one footprint. This module finds the parts, so
that each pair is judged once, and checks everything around them.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path

from kicad_terrarium.core.datasheets import Datasheet, file_name, read_datasheets
from kicad_terrarium.core.discover import (
    cached_symbols,
    find_lib_ids,
    footprint_words,
    placed_symbols,
)
from kicad_terrarium.core.footprints import (
    board_footprint_ids,
    board_models,
    embedded_files,
    model_words,
    placed_pads,
    read_board,
    read_footprint,
)
from kicad_terrarium.core.formats import kicad_for_sheets
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.kicad import find_setup
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_PREFIX
from kicad_terrarium.core.matching import Matcher, Pair, listed, number_order, shortened
from kicad_terrarium.core.model_files import ModelChecker
from kicad_terrarium.core.models import (
    DEFAULT_LEVEL,
    Diagnostic,
    DiagnosticLevel,
    FootprintId,
    Level,
    PlacedSymbol,
    ResolutionResult,
    ResolvedLibrary,
    by_library,
)
from kicad_terrarium.core.portable import PathError, ProjectFiles, path_in_project
from kicad_terrarium.core.project import own_entries, read_sheet_tree, root_to_check
from kicad_terrarium.core.resolve import resolve_library_details
from kicad_terrarium.core.sexpr import Node, SExprError
from kicad_terrarium.core.sources import FOOTPRINTS, SYMBOLS, LibraryKind, edited_parts, kicads_own
from kicad_terrarium.core.stock import StockLibraries, stock_libraries

_STACKED = re.compile(r"\[(.+)\]")
_RANGE = re.compile(r"(\D*)(\d+)-(\D*)(\d+)")
_LONGEST_RANGE = 1000
_ABOUT_PLACED_PADS = {"pin-pad-mismatch", "pad-without-pin"}


def pin_numbers(written: str) -> set[str]:
    """The pads one pin stands for. KiCad 10 writes stacked pins as ``[1,3-5]``."""
    stacked = _STACKED.fullmatch(written)
    if stacked is None:
        return {written} if written else set()
    numbers: set[str] = set()
    for part in stacked[1].split(","):
        item = part.strip()
        span = _RANGE.fullmatch(item)
        if span is None or span[1] != (span[3] or span[1]):
            numbers.add(item)
            continue
        first, last = int(span[2]), int(span[4])
        if not 0 <= last - first <= _LONGEST_RANGE:
            numbers.add(item)
            continue
        numbers |= {f"{span[1]}{number}" for number in range(first, last + 1)}
    return numbers


def _pins(symbol: Node) -> dict[str, str]:
    """A symbol's pins and their names. A pin drawn twice can have several, joined by a slash."""
    names: dict[str, dict[str, None]] = {}
    for pin in symbol.walk():
        if pin.head == "pin":
            name = pin.value_of("name") or ""
            for number in pin_numbers(pin.value_of("number") or ""):
                known = names.setdefault(number, {})
                if name not in {"", "~"}:
                    known[name] = None
    return {number: "/".join(known) for number, known in names.items()}


def cache_symbol_pins(sheet_text: str) -> dict[str, dict[str, str]]:
    """The pins of each definition stored in a schematic, by its name there."""
    return {name: _pins(symbol) for name, symbol in cached_symbols(sheet_text)}


def unconnected_pins(sheet_text: str) -> dict[str, frozenset[str]]:
    """The pins of each stored definition that KiCad shows as unconnected inside the part."""
    found: dict[str, frozenset[str]] = {}
    for name, symbol in cached_symbols(sheet_text):
        types: dict[str, set[str | None]] = {}
        for pin in symbol.walk():
            if pin.head == "pin":
                for number in pin_numbers(pin.value_of("number") or ""):
                    types.setdefault(number, set()).add(pin.text())
        found[name] = frozenset(
            number for number, kinds in types.items() if kinds == {"no_connect"}
        )
    return found


def mapped_symbols(sheet_text: str) -> set[str]:
    """Definitions stored in a schematic that carry KiCad 11 pin maps, by name."""
    return {
        name for name, symbol in cached_symbols(sheet_text) if symbol.first("pin_maps") is not None
    }


def default_footprints(sheet_text: str) -> dict[str, str]:
    """The footprint each stored definition brings along when it is placed again."""
    return {
        name: item.text(1) or ""
        for name, symbol in cached_symbols(sheet_text)
        for item in symbol.all("property")
        if item.text() == "Footprint"
    }


def _sealed(footprint: FootprintId) -> FootprintId:
    """What the footprint is called after ``seal`` has copied it into the project."""
    return replace(footprint, library=TERRARIUM_LIBRARY_PREFIX + footprint.library)


@dataclass
class AuditReport:
    findings: list[Diagnostic] = field(default_factory=list)
    symbols: int = 0
    datasheet_parts: int = 0


@dataclass(frozen=True)
class _Placement:
    sheet: Path
    item: PlacedSymbol
    pins: dict[str, str] | None
    unconnected: frozenset[str]
    mapped: bool


@dataclass
class _Match:
    """A symbol on a footprint, and the parts that are made of the two."""

    pair: Pair
    file: Path
    references: list[str] = field(default_factory=list)


class _Auditor:
    def __init__(self, root: Path, level: Level) -> None:
        self.root = root
        self.level = level
        self.files = ProjectFiles(root.parent)
        self.setup = find_setup(root)
        self.report = AuditReport()
        self.modules: dict[Path, Node] = {}
        self.matcher = Matcher(self.setup)
        self.matches: dict[object, _Match] = {}
        self.datasheets: dict[str, Datasheet | None] = {}
        self.named: set[str] = set()
        self.stock: StockLibraries | None = None
        self.not_here: Counter[str] = Counter()
        self.unavailable: dict[str, list[_Placement]] = {}
        self.outside: set[str] = set()
        self.board = root.with_suffix(".kicad_pcb")
        self.placed: dict[tuple[str, str], frozenset[str]] = {}

    def note(self, code: str, message: str, path: Path, level: DiagnosticLevel = "error") -> None:
        self.report.findings.append(Diagnostic(level, message, path, code))

    def run(self) -> AuditReport:
        tree = read_sheet_tree(self.root)
        self.report.findings += tree.problems
        kicad = kicad_for_sheets(read_utf8(sheet) for sheet in tree.sheets)
        self.stock = stock_libraries(kicad)
        self.models = ModelChecker(self.files, self.setup, kicad)
        self._check_copies(tree.sheets)
        self._read_datasheets()
        placements = [item for sheet in tree.sheets for item in self._placements(sheet)]
        self.report.symbols = len(placements)
        self.report.datasheet_parts = sum(
            self._datasheet(placement.item) is not None for placement in placements
        )
        libraries = resolve_library_details(self.setup, table_name="fp-lib-table")
        self._check_containment(placements, libraries)
        self._read_placed_pads()
        for placement in placements:
            self._check_placement(placement, libraries)
        self._check_matches()
        self._report_unavailable(libraries)
        self._report_not_here()
        self._check_defaults(placements, libraries)
        for path, footprint in sorted(self.modules.items()):
            self._check_models(footprint, path, embedded_files(footprint))
        self._check_edited(tree.sheets, libraries)
        self._check_board()
        self.report.findings += self.models.notes(self.root)
        self._check_orphans({sheet.resolve() for sheet in tree.sheets})
        return self.report

    def _check_copies(self, sheets: list[Path]) -> None:
        """Sheets that hold different versions of one library symbol."""
        known: dict[str, set[str]] = {}
        for sheet in sheets:
            for name, drawn in cache_symbol_pins(read_utf8(sheet)).items():
                pins = set(drawn)
                if ":" in name and known.setdefault(name, pins) != pins:
                    self.note(
                        "cache-conflict",
                        f"cached definition for {name} differs between sheets",
                        sheet,
                    )

    def _read_datasheets(self) -> None:
        self.datasheets, problems = read_datasheets(self.root.parent)
        self.report.findings += problems
        for part, datasheet in self.datasheets.items():
            package = datasheet.package if datasheet is not None else None
            if datasheet is not None and package is not None and not self.matcher.knows(package):
                self.datasheets[part] = None
                self.note(
                    "invalid-datasheet-file",
                    f"{datasheet.shown}: KiCad has no footprint {package}",
                    datasheet.path,
                )

    def _read_placed_pads(self) -> None:
        """What is on the board already. ``_check_board`` reports one that can't be read."""
        with suppress(ValueError):
            if self.board.is_file():
                self.placed = placed_pads(read_board(read_utf8(self.board)))

    def _datasheet(self, item: PlacedSymbol) -> Datasheet | None:
        """The file for this part, named after its value or its symbol.

        A file for its value that can't be used isn't replaced by the one for its symbol,
        which may be about another version of the part.
        """
        names = file_name(item.value), file_name(item.symbol_id.name)
        return next((self.datasheets[name] for name in names if name in self.datasheets), None)

    def _placements(self, sheet: Path) -> Iterator[_Placement]:
        """Parts that end up on the board, with one entry for all units of a part."""
        text = read_utf8(sheet)
        pins, unconnected = cache_symbol_pins(text), unconnected_pins(text)
        mapped = mapped_symbols(text)
        seen: set[tuple[str, str, str]] = set()
        for item in placed_symbols(text):
            self.named |= {file_name(item.value), file_name(item.symbol_id.name)}
            key = (item.reference, item.definition, item.footprint)
            if not item.on_board or item.dnp or item.reference.startswith("#") or key in seen:
                continue
            seen.add(key)
            yield _Placement(
                sheet,
                item,
                pins.get(item.definition),
                unconnected.get(item.definition, frozenset()),
                item.remapped or item.definition in mapped,
            )

    def _check_containment(self, placements: list[_Placement], libraries: ResolutionResult) -> None:
        used = {item.item.footprint.partition(":")[0] for item in placements}
        for name in sorted(used & set(libraries.libraries)):
            library = libraries.libraries[name]
            if self._may_stay_out(name, libraries) is not None:
                continue
            try:
                self.files.find(path_in_project(library.entry.uri))
                contained = library.entry.scope == "project"
            except PathError:
                contained = False
            if not contained:
                self.outside.add(name)
                self.note(
                    "external-footprint-library",
                    f"footprint library {name!r} is not contained in the project"
                    + self._namesake(name, library),
                    library.path,
                )

    def _namesake(self, name: str, library: ResolvedLibrary) -> str:
        """What to add when others find KiCad's own library under this name instead."""
        if self.level is not Level.PORTABLE or library.entry.scope == "project":
            return ""
        if self.stock is None or not self.stock.has_library("footprints", name):
            return ""
        return f"; it is {library.path} here, but others get KiCad's own"

    def _check_edited(self, sheets: list[Path], libraries: ResolutionResult) -> None:
        """Parts that others have differently, because somebody changed KiCad's own ones here."""
        if self.level is not Level.PORTABLE or self.stock is None:
            return
        drawn = [read_utf8(sheet) for sheet in sheets]
        used = [value for text in drawn for value in find_lib_ids(text)]
        symbols = resolve_library_details(self.setup)
        self._report_edited(SYMBOLS, symbols, used, drawn, self.stock)
        used = [word.text for text in drawn for word in footprint_words(text)]
        try:
            placed = [read_utf8(self.board)] if self.board.is_file() else []
            used += [value for text in placed for value in board_footprint_ids(text)]
        except ValueError:
            placed = []
        self._report_edited(FOOTPRINTS, libraries, used, placed, self.stock)

    def _report_edited(
        self,
        kind: LibraryKind,
        libraries: ResolutionResult,
        used: list[str],
        documents: list[str],
        stock: StockLibraries,
    ) -> None:
        edited = edited_parts(self.setup, kind, libraries, by_library(used), stock, documents)
        for library, names in edited.items():
            for name in names:
                self.note(
                    "edited-kicad-part",
                    f"{library}:{name} was changed in KiCad's own library on this computer: no "
                    f"release up to {stock.newest} has these {kind.contacts}, so others don't "
                    "either; kt seal copies yours into the project",
                    libraries.libraries[library].path,
                )

    def _has_footprint(self, footprint: FootprintId, libraries: ResolutionResult) -> bool:
        """Whether everyone who gets the project can find this footprint."""
        library = libraries.libraries.get(footprint.library)
        if library is not None and library.entry.scope == "project":
            return (library.path / f"{footprint.name}.kicad_mod").is_file()
        return self._kicad_has(footprint.library, footprint.name)

    def _check_defaults(self, placements: list[_Placement], libraries: ResolutionResult) -> None:
        """Parts that would come without their footprint when somebody places them again.

        A library that is reported already is left out, because its footprints come back with it.
        """
        reported = self.outside | self.unavailable.keys()
        lost: dict[tuple[str, bool], list[tuple[str, FootprintId, Path]]] = {}
        for (name, value), sheet in sorted(self._defaults(placements).items()):
            try:
                footprint = FootprintId.parse(value)
            except ValueError:
                continue
            if footprint.library in reported or self._has_footprint(footprint, libraries):
                continue
            sealed = _sealed(footprint)
            has_copy = sealed.library in libraries.libraries and self._has_footprint(
                sealed, libraries
            )
            lost.setdefault((footprint.library, has_copy), []).append((name, footprint, sheet))
        for (library, has_copy), parts in lost.items():
            names = list(dict.fromkeys(name for name, _footprint, _sheet in parts))
            asked = list(dict.fromkeys(footprint for _name, footprint, _sheet in parts))
            if len(asked) == 1:
                what, hint = str(asked[0]), f"choose {_sealed(asked[0])} instead"
            else:
                what = f"{len(asked)} footprints from {library}"
                hint = f"choose them from {_sealed(asked[0]).library} instead"
            self.note(
                "lost-default-footprint",
                f"{shortened(names)}: placed again, {'it asks' if len(names) == 1 else 'they ask'} "
                f"for {what}, which others don't have{f'; {hint}' if has_copy else ''}",
                parts[0][2],
                "warning",
            )

    @staticmethod
    def _defaults(placements: list[_Placement]) -> dict[tuple[str, str], Path]:
        """Each used symbol with the footprint it asks for, and the first sheet that has it."""
        found: dict[tuple[str, str], Path] = {}
        for sheet in dict.fromkeys(item.sheet for item in placements):
            parts = {
                item.item.definition: str(item.item.symbol_id)
                for item in placements
                if item.sheet == sheet
            }
            for definition, value in default_footprints(read_utf8(sheet)).items():
                if definition in parts:
                    found.setdefault((parts[definition], value), sheet)
        return found

    def _kicad_has(self, library: str, name: str) -> bool:
        """Whether some release of KiCad ships this footprint, or kt has no list to tell."""
        stock = self.stock
        return stock is None or stock.releases_with("footprints", library, name) is not None

    def _may_stay_out(self, nickname: str, libraries: ResolutionResult) -> str | None:
        """The library of KiCad's own behind a nickname, if the project may rely on it."""
        if self.level is not Level.PORTABLE or self.stock is None:
            return None
        name = kicads_own(self.setup, FOOTPRINTS, nickname, libraries.rows.get(nickname))
        known = name is not None and self.stock.has_library("footprints", name)
        return name if known else None

    def _module(self, placement: _Placement, libraries: ResolutionResult) -> Path | None:
        """Where the placement's footprint file is, or None after reporting what is wrong.

        A footprint that KiCad ships may be missing on this computer.
        """
        reference, footprint = placement.item.reference, placement.item.footprint
        sheet = placement.sheet
        if not footprint:
            symbol = placement.item.symbol_id
            self.note(
                "unassigned-footprint",
                f"{reference} ({symbol}) has no footprint [{sheet.name}]",
                sheet,
            )
            return None
        try:
            link = FootprintId.parse(footprint)
        except ValueError:
            self.note(
                "invalid-footprint-id", f"{reference}: malformed footprint ID {footprint!r}", sheet
            )
            return None
        library = libraries.libraries.get(link.library)
        shipped = self._may_stay_out(link.library, libraries)
        if shipped is not None:
            folder = self.setup.share / FOOTPRINTS.stock / f"{shipped}{FOOTPRINTS.suffix}"
        elif library is not None and library.path.is_dir():
            folder = library.path
        else:
            self.unavailable.setdefault(link.library, []).append(placement)
            return None
        module = folder / f"{link.name}.kicad_mod"
        if not module.is_file() and not (shipped and self._kicad_has(shipped, link.name)):
            self.note(
                "missing-footprint", f"{reference}: {footprint} has no .kicad_mod file", module
            )
            return None
        return module

    def _read_module(self, reference: str, module: Path) -> str | None:
        """The footprint's text, or None after reporting why it can't be used."""
        try:
            text = read_utf8(module)
            self.modules[module] = read_footprint(text)
        except UnicodeError:
            message = f"{reference}: {module.name} isn't UTF-8 text"
        except (OSError, ValueError) as error:
            message = f"{reference}: {module.name}: {error}"
        else:
            return text
        self.note("invalid-footprint", message, module)
        return None

    def _check_placement(self, placement: _Placement, libraries: ResolutionResult) -> None:
        """Get a part ready for its comparison, unless there is nothing to compare it with."""
        item, text = placement.item, None
        module = self._module(placement, libraries)
        placed = (
            self.placed.get((item.reference, item.footprint)) if ":" in item.footprint else None
        )
        if module is not None and module.is_file():
            text = self._read_module(item.reference, module)
            module = module if text is not None else None
        elif module is not None and placed is None:
            self.not_here[item.footprint] += 1
        if module is None and placed is None:
            return
        if placement.pins is None:
            self.note(
                "missing-cache-symbol",
                f"{item.reference}: its sheet has no copy of the symbol {item.definition}, so "
                "KiCad can't draw or connect it",
                placement.sheet,
            )
            return
        if placement.mapped:
            self.note(
                "pin-map-not-checked",
                f"{item.reference}: uses a KiCad 11 pin map, so its pins weren't compared "
                f"with the pads of {item.footprint}",
                placement.sheet,
                "warning",
            )
            return
        datasheet = self._datasheet(item)
        footprint, name = FootprintId.parse(item.footprint), item.symbol_id.name
        pair = Pair(name, placement.pins, footprint, text, datasheet, placement.unconnected, placed)
        pins = frozenset(placement.pins.items())
        same = (name, pins, placement.unconnected, footprint, datasheet and datasheet.path, placed)
        file = module if module is not None and text is not None else placement.sheet
        self.matches.setdefault(same, _Match(pair, file)).references.append(item.reference)

    def _check_matches(self) -> None:
        for match in self.matches.values():
            references, datasheet = sorted(match.references, key=number_order), match.pair.datasheet
            parts = listed(references)
            try:
                problems = list(self.matcher.check(match.pair, references))
            except SExprError as error:
                self.note("invalid-footprint", f"{parts}: {match.file.name}: {error}", match.file)
                continue
            for level, code, message in problems:
                path = match.file
                if datasheet is not None and datasheet.shown in message:
                    path = datasheet.path
                elif match.pair.placed is not None and code in _ABOUT_PLACED_PADS:
                    path = self.board
                self.note(code, f"{parts}: {message}", path, level)
        for part, datasheet in self.datasheets.items():
            if datasheet is not None and part not in self.named:
                self.note(
                    "unused-datasheet-file",
                    f"{datasheet.shown}: no part here has this value or symbol name",
                    datasheet.path,
                    "warning",
                )

    def _report_unavailable(self, libraries: ResolutionResult) -> None:
        """One line for each footprint library that this computer can't open."""
        for name, placements in sorted(self.unavailable.items()):
            references = {placement.item.reference for placement in placements}
            reason = libraries.problems.get(name)
            self.note(
                "unknown-footprint-library",
                f"{shortened(sorted(references, key=number_order))}: footprint library {name!r} is "
                "unavailable" + (f": {reason.message}" if reason is not None else ""),
                placements[0].sheet,
            )

    def _report_not_here(self) -> None:
        """One line for all parts whose footprint only other computers have."""
        if not self.not_here:
            return
        self.note(
            "unchecked-footprints",
            f"{self.not_here.total()} placed part(s) weren't compared with their pads, because "
            f"this computer doesn't have KiCad's own {shortened(sorted(self.not_here))}",
            self.root,
            "warning",
        )

    def _check_models(self, footprint: Node, owner: Path, embedded: dict[str, bool]) -> None:
        for word in model_words(footprint):
            problem = self.models.check(word.text, owner, embedded)
            if problem is not None and problem not in self.report.findings:
                self.report.findings.append(problem)

    def _check_board(self) -> None:
        if not self.board.is_file():
            return
        try:
            board = read_board(read_utf8(self.board))
        except ValueError as error:
            self.note("invalid-board", f"cannot read {self.board.name}: {error}", self.board)
            return
        for footprint, embedded in board_models(board):
            self._check_models(footprint, self.board, embedded)

    def _check_orphans(self, reached: set[Path]) -> None:
        """Sheets nobody opens, leaving out backups and projects of their own."""
        orphans = [
            entry
            for entry in own_entries(self.root.parent)
            if entry.suffix == ".kicad_sch" and entry.resolve() not in reached
        ]
        if not orphans:
            return
        several = len(orphans) > 1
        names = listed([entry.relative_to(self.root.parent).as_posix() for entry in orphans])
        self.note(
            "orphaned-sheet",
            f"{f'{len(orphans)} sheets are' if several else 'sheet is'} not reachable from "
            f"{self.root.name}: {names}",
            self.root if several else orphans[0],
            "warning",
        )


def audit_project(root: Path, level: Level = DEFAULT_LEVEL) -> AuditReport:
    """Find parts, pads, sheets and models that will cause trouble on handoff.

    At the ``PORTABLE`` level, KiCad's own footprint libraries may stay outside.
    """
    sheet, notes = root_to_check(root)
    report = _Auditor(sheet, level).run()
    report.findings[:0] = notes
    return report
