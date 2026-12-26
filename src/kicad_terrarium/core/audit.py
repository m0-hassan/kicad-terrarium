"""Read-only checks for mechanical schematic, footprint and 3D-model mistakes.

``core.matching`` judges one symbol on one footprint. This module finds the parts, so
that each pair is judged once, and checks everything around them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path

from kicad_terrarium.core.datasheets import Datasheet, PartNames, read_datasheets
from kicad_terrarium.core.definitions import (
    Definition,
    default_footprint,
    read_definitions,
)
from kicad_terrarium.core.discover import (
    find_lib_ids,
    footprint_words,
    placed_symbols,
    sheet_files,
)
from kicad_terrarium.core.extract import SymbolDefinition, pluck_symbols
from kicad_terrarium.core.fingerprints import footprint_fingerprint, symbol_fingerprint
from kicad_terrarium.core.footprints import (
    board_footprint_ids,
    board_models,
    embedded_files,
    is_outline,
    linked_library,
    model_words,
    pad_names,
    placed_parts,
    read_board,
    read_footprint,
    shared_pads,
)
from kicad_terrarium.core.formats import kicad_for_sheets
from kicad_terrarium.core.installed import InstalledLibraries, edited_parts, kicads_own
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.kicad import find_setup
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS, LibraryKind
from kicad_terrarium.core.library import registered_library, source_definitions
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_PREFIX
from kicad_terrarium.core.marks import PinEnds, pin_ends
from kicad_terrarium.core.matching import (
    NO_FOOTPRINT,
    Matcher,
    Pair,
    begins_with_anode,
    is_active,
    listed,
    lost_wires,
    number_order,
    shortened,
)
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
from kicad_terrarium.core.overlay import Drift
from kicad_terrarium.core.pads import pad_nets, printed_places
from kicad_terrarium.core.parts import Part, soldered_units, whole_parts
from kicad_terrarium.core.portable import PathError, ProjectFiles
from kicad_terrarium.core.project import (
    is_earlier_version,
    own_entries,
    project_file_of,
    projects_sharing_folder,
    read_sheet_tree,
    root_sheet_of,
    root_to_check,
)
from kicad_terrarium.core.recover import FootprintCopies, Outdated, SymbolCopies
from kicad_terrarium.core.resolve import resolve_library_details
from kicad_terrarium.core.sexpr import Node, SExprError
from kicad_terrarium.core.stock import StockLibraries, stock_libraries

_ABOUT_PLACED_PADS = {"pin-pad-mismatch", "pad-without-pin"}
_ONLY_SIMULATED = {"Simulation_SPICE", "pspice"}


def _is_empty(sheet: Path) -> bool:
    """Whether nobody misses a sheet, because it has no parts and opens no other sheet."""
    try:
        text = read_utf8(sheet)
        return not find_lib_ids(text) and not sheet_files(text)
    except (OSError, ValueError):
        return False


def _sealed(footprint: FootprintId) -> FootprintId:
    """What the footprint is called after ``seal`` has copied it into the project."""
    return replace(footprint, library=TERRARIUM_LIBRARY_PREFIX + footprint.library)


@dataclass
class AuditReport:
    """``datasheet_parts`` counts the parts that were compared with a datasheet file.

    ``questions`` are what only the datasheet or a look at the footprint can answer.
    """

    findings: list[Diagnostic] = field(default_factory=list)
    questions: list[Diagnostic] = field(default_factory=list)
    symbols: int = 0
    datasheet_parts: int = 0


@dataclass
class _Match:
    """A symbol on a footprint, and the parts that are made of the two.

    ``update_disconnects`` says that they would lose a net with the library's version.
    """

    pair: Pair
    file: Path
    references: list[str] = field(default_factory=list)
    update_disconnects: bool = False


class _Auditor:
    """One pass over one project. Each check reports what it finds and carries on."""

    def __init__(self, root: Path, level: Level) -> None:
        self.root = root
        self.level = level
        self.setup = find_setup(root)
        self.files = ProjectFiles(root.parent, self.setup.text_variables)
        self.tree = read_sheet_tree(root)
        self.report = AuditReport(findings=list(self.tree.problems))
        kicad = kicad_for_sheets(read_utf8(sheet) for sheet in self.tree.sheets)
        self.stock = stock_libraries(kicad)
        self.models = ModelChecker(self.files, self.setup, kicad)
        self.symbols = resolve_library_details(self.setup)
        self.libraries = resolve_library_details(self.setup, table_name="fp-lib-table")
        self.definitions: dict[str, dict[str, SymbolDefinition]] = {}
        self.modules: dict[Path, tuple[str, Node]] = {}
        self.matcher = Matcher(self.setup)
        self.matches: dict[object, _Match] = {}
        self.ends: dict[Path, Mapping[str, PinEnds]] = {}
        self.datasheets: dict[str, Datasheet | None] = {}
        self.items: list[PlacedSymbol] = []
        self.names = PartNames(())
        self.not_here: Counter[str] = Counter()
        self.unavailable: dict[str, list[Part]] = {}
        self.outside: set[str] = set()
        self.missing: set[FootprintId] = set()
        self.project_file = project_file_of(root)
        self.board = self.project_file.with_suffix(".kicad_pcb")
        self.board_text = ""
        self.placed: dict[tuple[str, str], list[Node]] = {}

    @cached_property
    def copies(self) -> FootprintCopies:
        """The board's own footprints."""
        return FootprintCopies(self.board_text)

    def note(
        self,
        code: str,
        message: str,
        path: Path,
        level: DiagnosticLevel = "error",
        *,
        row: str = "",
        name: str = "",
    ) -> None:
        self.report.findings.append(Diagnostic(level, message, path, code, row, name))

    def run(self) -> AuditReport:
        kept = {sheet: read_definitions(read_utf8(sheet)) for sheet in self.tree.sheets}
        self._check_copies(kept)
        placements = whole_parts(
            item for sheet, known in kept.items() for item in self._placements(sheet, known)
        )
        self.names = PartNames(self.items)
        self._read_datasheets()
        self.report.symbols = len(placements)
        self._check_containment(placements)
        self._read_placed_parts()
        for placement in placements:
            self._check_placement(placement)
        self._check_matches()
        self._report_unavailable()
        self._report_not_here()
        self._check_defaults(placements)
        for path, (library, footprint) in sorted(self.modules.items()):
            self._check_models(library, footprint, path, embedded_files(footprint))
        self._check_edited()
        self._check_updates()
        self._check_moved_pads()
        self._check_board()
        self.report.findings += self.models.notes(self.root)
        self._check_orphans()
        return self.report

    def _check_copies(self, kept: dict[Path, dict[str, Definition]]) -> None:
        """Sheets that hold different versions of one library symbol."""
        known: dict[str, set[str]] = {}
        for sheet, definitions in kept.items():
            for name, definition in definitions.items():
                pins = set(definition.pins)
                if ":" in name and known.setdefault(name, pins) != pins:
                    self.note(
                        "cache-conflict",
                        f"cached definition for {name} differs between sheets",
                        sheet,
                    )

    def _read_datasheets(self) -> None:
        self.datasheets, problems = read_datasheets(self.root.parent, self.names)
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

    def _read_placed_parts(self) -> None:
        """What is on the board already. ``_check_board`` reports one that can't be read."""
        with suppress(ValueError):
            if self.board.is_file():
                self.board_text = read_utf8(self.board)
                self.placed = placed_parts(read_board(self.board_text))

    def _placed_pads(self, copies: list[Node], pins: Iterable[str]) -> frozenset[str]:
        """The pads that a part has on the board.

        Those that somebody connected there without a pin are fine, so they are left out.
        """
        pads = shared_pads(copies)
        return pads.difference(pad_nets(self.board_text, copies, pads.difference(pins)))

    def _datasheet(self, item: PlacedSymbol) -> Datasheet | None:
        """The file for this part. See ``PartNames`` for its name.

        A file for its order number or value that can't be used isn't replaced by the one for its
        symbol, which may be about another version of the part.
        """
        names = self.names.of(item)
        return next((self.datasheets[name] for name in names if name in self.datasheets), None)

    def _placements(self, sheet: Path, known: dict[str, Definition]) -> Iterator[Part]:
        """The symbols of a sheet that end up on the board."""
        text = read_utf8(sheet)
        places = self.tree.places.get(sheet, ())
        self.items += placed_symbols(text, places)
        yield from soldered_units(sheet, text, known, places)

    def _folder(self, name: str) -> Path | None:
        """The folder of a footprint library, if everybody who gets the project has it."""
        library = self.libraries.libraries.get(name)
        if library is None or library.entry.scope != "project":
            return None
        try:
            return self.files.find_written(library.entry.uri)
        except PathError:
            return None

    def _check_containment(self, placements: list[Part]) -> None:
        """Libraries that others don't have, or that hide different ones of KiCad's own here."""
        used = by_library(item.item.footprint for item in placements)
        for name in sorted(used.keys() & self.libraries.libraries.keys()):
            library = self.libraries.libraries[name]
            if self._may_stay_out(name) is not None or self._folder(name) is not None:
                continue
            hidden = self._hidden_parts(FOOTPRINTS, library, used[name])
            if hidden is None:
                self.note(
                    "external-footprint-library",
                    f"footprint library {name!r} is not contained in the project",
                    library.path,
                    row=FOOTPRINTS.stock,
                    name=name,
                )
            elif hidden:
                self._note_hidden(FOOTPRINTS, library, hidden)
            if hidden != []:
                self.outside.add(name)
        used = by_library(str(item.symbol_id) for item in self.items)
        for name in sorted(used.keys() & self.symbols.libraries.keys()):
            library = self.symbols.libraries[name]
            if self._kicads_own(SYMBOLS, name) is None:
                hidden = self._hidden_parts(SYMBOLS, library, used[name])
                if hidden:
                    self._note_hidden(SYMBOLS, library, hidden)

    def _hidden_parts(
        self, kind: LibraryKind, library: ResolvedLibrary, used: set[str]
    ) -> list[str] | None:
        """Used parts that others get in another version, from KiCad's library with this name.

        None if KiCad has no such library. The list is empty for a copy of KiCad's libraries in
        a folder of the user's own, because the parts in it are the same.
        """
        name, stock = library.entry.nickname, self.stock
        if self.level is not Level.PORTABLE or library.entry.scope == "project":
            return None
        if stock is None or not stock.has_library(kind.stock, name):
            return None
        return [
            part
            for part in sorted(used, key=number_order)
            if self._fingerprint(kind, library, part)
            not in stock.fingerprints(kind.stock, name, part)
        ]

    def _note_hidden(self, kind: LibraryKind, library: ResolvedLibrary, parts: list[str]) -> None:
        self.note(
            f"external-{kind.part}-library",
            f"the {kind.noun} {library.entry.nickname} is {library.path} here, but others get "
            f"KiCad's own, where {shortened(parts)} {'is' if len(parts) == 1 else 'are'} different "
            "or missing",
            library.path,
        )

    def _fingerprint(self, kind: LibraryKind, library: ResolvedLibrary, part: str) -> str:
        """The fingerprint of a part in a library here, or nothing if it can't be read there."""
        with suppress(OSError, ValueError):
            if kind is FOOTPRINTS:
                return footprint_fingerprint(read_utf8(library.path / f"{part}.kicad_mod"))
            needed, missing = pluck_symbols(self._definitions(library.entry.nickname), {part})
            if not missing:
                return symbol_fingerprint(item.block for item in needed.values())
        return ""

    def _check_edited(self) -> None:
        """Parts that others have differently, because somebody changed KiCad's own ones here."""
        if self.level is not Level.PORTABLE or self.stock is None:
            return
        drawn = [read_utf8(sheet) for sheet in self.tree.sheets]
        used = [value for text in drawn for value in find_lib_ids(text)]
        self._report_edited(SYMBOLS, self.symbols, used, drawn, self.stock)
        used = [word.text for text in drawn for word in footprint_words(text)]
        try:
            placed = [read_utf8(self.board)] if self.board.is_file() else []
            used += [value for text in placed for value in board_footprint_ids(text)]
        except ValueError:
            placed = []
        self._report_edited(FOOTPRINTS, self.libraries, used, placed, self.stock)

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
                    f"release up to {stock.newest} has these {listed(kind.contacts)}, so others "
                    "don't either; kt seal copies yours into the project",
                    libraries.libraries[library].path,
                )

    def _check_updates(self) -> None:
        """Parts that would lose wires if somebody updated their symbols from the library.

        KiCad's own libraries are large. While a design has the pins of the KiCad here, they
        aren't read.
        """
        texts = {sheet: read_utf8(sheet) for sheet in self.tree.sheets}
        copies = SymbolCopies(texts, self.tree.places)
        here = stock_libraries(self.setup.version.major) or self.stock
        for symbol in copies:
            nickname, _colon, name = symbol.partition(":")
            shipped = self._kicads_own(SYMBOLS, nickname)
            if shipped is not None and here is not None:
                if copies.fingerprints(symbol) <= here.fingerprints(SYMBOLS.stock, shipped, name):
                    continue
            needed, missing = pluck_symbols(self._definitions(nickname), {name})
            if missing:
                continue
            found = copies.outdated([symbol], [part.block for part in needed.values()])
            if found is None:
                continue
            losing = {part: self._losing(part, found) for part in found.parts}
            parts = [part for part, pins in losing.items() if pins]
            if not parts:
                continue
            library = "KiCad's library" if shipped is not None else f"the library {nickname}"
            what = lost_wires(name, library, set[str]().union(*losing.values()), found.pins)
            self.note(
                "symbol-changed",
                f"{shortened(parts)}: {what}{self._way_to_keep(nickname, name)}",
                found.parts[parts[0]],
                "warning",
            )

    def _losing(self, reference: str, found: Outdated) -> set[str]:
        """The pins of a part that an update would take off their nets, going by the board.

        One that isn't connected has nothing to lose. One that goes where another pin was gets
        that pin's net, and this can be the same. All pins count if the part isn't there yet.
        """
        pins, moved = found.pins.numbers, found.pins.moved
        copies = [
            node for (part, _), nodes in self.placed.items() if part == reference for node in nodes
        ]
        if not copies:
            return pins
        nets = pad_nets(self.board_text, copies, pins.union(*moved.values()))
        return {
            pin
            for pin in pins & nets.keys()
            if not any(nets[pin] == nets.get(other) for other in moved.get(pin, ()))
        }

    def _way_to_keep(self, nickname: str, name: str) -> str:
        """How to keep the design's version of one of KiCad's own symbols, if KiCad changed it."""
        installed = InstalledLibraries(self.setup, SYMBOLS, self.symbols)
        if (
            self.level is not Level.PORTABLE
            or self._kicads_own(SYMBOLS, nickname) is None
            or installed.was_edited(nickname, name)
        ):
            return ""
        return "; kt seal --level sealed keeps the design's version"

    def _check_moved_pads(self) -> None:
        """Parts with pads or holes that are elsewhere on the board than in their library.

        Those that an update would take off their nets are reported already.
        """
        reported = {
            str(match.pair.footprint) for match in self.matches.values() if match.update_disconnects
        }
        installed = InstalledLibraries(self.setup, FOOTPRINTS, self.libraries)
        for footprint in sorted({name for _reference, name in self.placed} - reported):
            nickname, _colon, name = footprint.partition(":")
            library = self.libraries.libraries.get(nickname)
            if library is None or installed.was_edited(nickname, name):
                continue
            drifts: dict[Drift, list[str]] = {}
            with suppress(OSError, ValueError):
                text = read_utf8(library.path / f"{name}.kicad_mod")
                drifts = self.copies.drifts([footprint], text)
            own = self._kicads_own(FOOTPRINTS, nickname) is not None
            where = "KiCad's library" if own else f"the library {nickname}"
            for drift, references in drifts.items():
                self.note(
                    "footprint-changed",
                    f"{shortened(sorted(set(references), key=number_order))}: {name} has other "
                    f"{listed(drift.contacts)} on the board than in {where}, so updating the "
                    f"footprint would change them{self._way_to_keep_pads(nickname, name)}",
                    self.board,
                    "warning",
                )

    def _way_to_keep_pads(self, nickname: str, name: str) -> str:
        """How to keep the board's version of one of KiCad's own footprints."""
        installed = InstalledLibraries(self.setup, FOOTPRINTS, self.libraries)
        kept = self.level is Level.PORTABLE and installed.drifted({nickname: [name]}, self.copies)
        return "; kt seal keeps the design's version" if kept else ""

    def _others_have(self, footprint: FootprintId) -> bool:
        """Whether everyone who gets the project can find this footprint."""
        library = self.libraries.libraries.get(footprint.library)
        if library is not None and library.entry.scope == "project":
            return (library.path / f"{footprint.name}.kicad_mod").is_file()
        return self._kicad_has(FOOTPRINTS, footprint.library, footprint.name)

    def _check_defaults(self, placements: list[Part]) -> None:
        """Parts that would come without their footprint when somebody places them again.

        What is reported already is left out: a missing footprint, and a library whose
        footprints come back with it.
        """
        reported = self.outside | self.unavailable.keys()
        lost: dict[tuple[str, bool], list[tuple[str, FootprintId, Path]]] = {}
        for (name, value), sheet in sorted(self._defaults(placements).items()):
            try:
                footprint = FootprintId.parse(value)
            except ValueError:
                continue
            if (
                footprint.library in reported
                or footprint in self.missing
                or self._others_have(footprint)
            ):
                continue
            sealed = _sealed(footprint)
            has_copy = sealed.library in self.libraries.libraries and self._others_have(sealed)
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

    def _defaults(self, placements: list[Part]) -> dict[tuple[str, str], Path]:
        """Each used symbol with the footprint it asks for, and the first sheet that has it."""
        found: dict[tuple[str, str], Path] = {}
        for placement in placements:
            footprint = self._default(placement)
            if footprint is not None:
                found.setdefault((str(placement.item.symbol_id), footprint), placement.sheet)
        return found

    def _default(self, placement: Part) -> str | None:
        """What a symbol asks for when somebody places it again.

        It comes from its library then, and the copy in the sheet may be older. The copy only
        counts while the library isn't here, because ``seal`` takes the symbol from there.
        KiCad's own symbols ask for footprints that come with them.
        """
        symbol, kept = placement.item.symbol_id, placement.definition
        shipped = self._kicads_own(SYMBOLS, symbol.library)
        if shipped is not None and self._kicad_has(SYMBOLS, shipped, symbol.name):
            return None
        library = self._definitions(symbol.library)
        if symbol.name in library:
            return default_footprint(library, symbol.name)
        return kept.footprint if kept is not None else None

    def _definitions(self, nickname: str) -> dict[str, SymbolDefinition]:
        """The symbols of a library, or none if it can't be read here."""
        if nickname not in self.definitions:
            self.definitions[nickname] = {}
            if nickname in self.symbols.libraries:
                source = registered_library(nickname, self.symbols.libraries[nickname].path)
                with suppress(OSError, ValueError):
                    self.definitions[nickname] = source_definitions(source)
        return self.definitions[nickname]

    def _kicad_has(self, kind: LibraryKind, library: str, name: str) -> bool:
        """Whether some release of KiCad ships this part, or kt has no list to tell."""
        stock = self.stock
        return stock is None or stock.releases_with(kind.stock, library, name) is not None

    def _kicads_own(self, kind: LibraryKind, nickname: str) -> str | None:
        """The library of KiCad's own that a nickname stands for here, if it is one."""
        rows = (self.symbols if kind is SYMBOLS else self.libraries).rows
        name = kicads_own(self.setup, kind, nickname, rows.get(nickname))
        if name is None or self.stock is None or not self.stock.has_library(kind.stock, name):
            return None
        return name

    def _may_stay_out(self, nickname: str) -> str | None:
        """The library of KiCad's own behind a nickname, if the project may rely on it."""
        return self._kicads_own(FOOTPRINTS, nickname) if self.level is Level.PORTABLE else None

    def _module(self, placement: Part) -> Path | None:
        """Where the placement's footprint file is, or None after reporting what is wrong.

        A footprint that KiCad ships may be missing on this computer.
        """
        reference, footprint = placement.item.reference, placement.item.footprint
        sheet = placement.sheet
        if not footprint:
            symbol = placement.item.symbol_id
            if symbol.library in _ONLY_SIMULATED:
                return None
            self.note(
                "unassigned-footprint",
                f"{reference} ({symbol}) has no footprint [{sheet.name}]",
                sheet,
                row=sheet.name,
                name=reference,
            )
            return None
        try:
            link = FootprintId.parse(footprint)
        except ValueError:
            self.note(
                "invalid-footprint-id", f"{reference}: malformed footprint ID {footprint!r}", sheet
            )
            return None
        library = self.libraries.libraries.get(link.library)
        shipped = self._may_stay_out(link.library)
        if shipped is not None:
            folder = self.setup.share / FOOTPRINTS.stock / f"{shipped}{FOOTPRINTS.suffix}"
        elif library is not None and library.path.is_dir():
            folder = library.path
        else:
            self.unavailable.setdefault(link.library, []).append(placement)
            return None
        module = folder / f"{link.name}.kicad_mod"
        if not module.is_file() and not (
            shipped and self._kicad_has(FOOTPRINTS, shipped, link.name)
        ):
            self.missing.add(link)
            message = f"{reference}: the library {link.library} has no footprint {link.name}"
            self.note("missing-footprint", message, module, row=footprint, name=reference)
            return None
        return module

    def _read_module(self, item: PlacedSymbol, module: Path) -> str | None:
        """The footprint's text, or None after reporting why it can't be used."""
        reference, library = item.reference, item.footprint.partition(":")[0]
        try:
            text = read_utf8(module)
            self.modules[module] = library, read_footprint(text)
        except UnicodeError:
            message = f"{reference}: {module.name} isn't UTF-8 text"
        except (OSError, ValueError) as error:
            message = f"{reference}: {module.name}: {error}"
        else:
            return text
        self.note("invalid-footprint", message, module)
        return None

    def _check_placement(self, placement: Part) -> None:
        """Get a part ready for its comparison, unless there is nothing to compare it with.

        Without a footprint, its pins can still be compared with its datasheet.
        """
        item, text = placement.item, None
        module = self._module(placement)
        copies = self._copies(item)
        if module is not None and module.is_file():
            text = self._read_module(item, module)
            module = module if text is not None else None
        elif module is not None and copies is None:
            self.not_here[item.footprint] += 1
        has_pads, datasheet = module is not None or copies is not None, self._datasheet(item)
        if not has_pads and datasheet is None:
            return
        definition = placement.definition
        if definition is None:
            self.note(
                "missing-cache-symbol",
                f"{item.reference}: its sheet has no copy of the symbol {item.definition}, so "
                "KiCad can't draw or connect it",
                placement.sheet,
            )
            return
        if item.remapped or definition.mapped:
            if has_pads:
                self.note(
                    "pin-map-not-checked",
                    f"{item.reference}: uses a KiCad 11 pin map, so its pins weren't compared "
                    f"with the pads of {item.footprint}",
                    placement.sheet,
                    "warning",
                )
            return
        footprint = FootprintId.parse(item.footprint) if has_pads else NO_FOOTPRINT
        name, pins, unconnected = item.symbol_id.name, definition.pins, definition.unconnected
        library = [read_footprint(text)] if text is not None else []
        if not is_active(item.reference):
            unconnected |= pins.keys() - placement.drawn
            if has_pads and all(map(is_outline, copies or library)):
                unconnected |= frozenset(pins)
        placed = self._placed_pads(copies, pins) if copies is not None else None
        known = [*map(pad_names, library), *([placed] if placed is not None else [])]
        lacking = {pin for pads in known for pin in pins.keys() - {*pads}}
        if not lacking <= unconnected:
            unconnected |= lacking & self._open_pins(placement)
        for copy in self.renamed.get(item.footprint, ()) if copies is None else ():
            unconnected |= lacking.intersection(pad_names(copy))
        has_package = datasheet is not None and datasheet.package is not None
        made = self.copies.as_library_parts(copies) if copies is not None and has_package else ()
        redrawn = begins_with_anode(pins) and self._has_other_mark(
            copies or [], text or self.matcher.kicads_diode(footprint.name)
        )
        shipped = self._asks_for(item, definition.footprint)
        facts = unconnected, placed, made, redrawn, shipped
        pair = Pair(name, pins, footprint, text, datasheet, *facts)
        drawn, source = frozenset(pins.items()), datasheet and datasheet.path
        same = name, drawn, footprint, source, *facts
        file = module if module is not None and text is not None else placement.sheet
        self.matches.setdefault(same, _Match(pair, file)).references.append(item.reference)
        self.report.datasheet_parts += datasheet is not None

    def _asks_for(self, item: PlacedSymbol, default: str | None) -> bool:
        """Whether a part is KiCad's own symbol on the footprint that KiCad chose for it."""
        library = self._kicads_own(SYMBOLS, item.symbol_id.library)
        return (
            library is not None
            and default == item.footprint
            and self._kicad_has(SYMBOLS, library, item.symbol_id.name)
        )

    @cached_property
    def renamed(self) -> dict[str, list[Node]]:
        """The board's footprints with a reference that no symbol has, by their link.

        Somebody may have changed the text on the board, so a part that seems to be missing there
        can be one of them.
        """
        known = {item.reference for item in self.items}
        return {name: copies for (part, name), copies in self.placed.items() if part not in known}

    def _copies(self, item: PlacedSymbol) -> list[Node] | None:
        """The part's footprints on the board, also if they don't say which library they are from.

        Scripts often leave the library out.
        """
        _library, linked, name = item.footprint.partition(":")
        if not linked:
            return None
        return self.placed.get((item.reference, item.footprint)) or self.placed.get(
            (item.reference, name)
        )

    def _has_other_mark(self, copies: list[Node], text: str) -> bool:
        """Whether the silkscreen of a diode is another one on the board than in the library."""
        if not text:
            return False
        texts = (self.board_text[copy.start : copy.end] for copy in copies)
        return any(printed_places(copy) != printed_places(text) for copy in texts)

    def _open_pins(self, placement: Part) -> set[str]:
        """The pins that lead nowhere in the design.

        While nothing at all is attached to a part, somebody still has to wire it. Then only
        those count that are marked as not connected.
        """
        drawn, crossed, joined = set[str](), set[str](), set[str]()
        for sheet in {sheet for sheet, _name in placement.copies}:
            if sheet not in self.ends:
                self.ends[sheet] = pin_ends(read_utf8(sheet), self.tree.places.get(sheet, ()))
            ends = self.ends[sheet].get(placement.item.reference, PinEnds())
            drawn |= ends.drawn
            crossed |= ends.crossed
            joined |= ends.joined
        return (drawn if joined else crossed) - joined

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
                if code == "footprint-changed":
                    used = match.pair.footprint
                    match.update_disconnects = True
                    message += self._way_to_keep_pads(used.library, used.name)
                if datasheet is not None and datasheet.shown in message:
                    path = datasheet.path
                elif match.pair.placed is not None and code in _ABOUT_PLACED_PADS:
                    path = self.board
                if level == "question":
                    asked = Diagnostic(level, f"{parts}: {message}", path, code)
                    self.report.questions.append(asked)
                else:
                    self.note(code, f"{parts}: {message}", path, level)
        for part, datasheet in self.datasheets.items():
            if datasheet is not None and part not in self.names:
                reason = "no part here has this value, order number or symbol name"
                if instead := self.names.instead(part):
                    right = " or ".join(f"{name}.json" for name in instead[:3])
                    reason = f"different parts can have this name; use {right}"
                self.note(
                    "unused-datasheet-file",
                    f"{datasheet.shown}: {reason}",
                    datasheet.path,
                    "warning",
                )

    def _report_unavailable(self) -> None:
        """One line for each footprint library that this computer can't open."""
        for name, placements in sorted(self.unavailable.items()):
            references = {placement.item.reference for placement in placements}
            problem = self.libraries.problems.get(name)
            code = "unknown-footprint-library"
            what = f"footprint library {name!r} is unavailable"
            if problem is not None:
                what += f": {problem.message}"
            elif inside := FOOTPRINTS.named(name, self.root.parent):
                code = "unlisted-library"
                place = " and ".join(str(path.relative_to(self.root.parent)) for path in inside)
                what = f"{place} is in the project, but not in its {FOOTPRINTS.table_name}"
            self.note(
                code,
                f"{shortened(sorted(references, key=number_order))}: {what}",
                placements[0].sheet,
                row=FOOTPRINTS.stock,
                name=name,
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

    def _check_models(
        self, library: str, footprint: Node, owner: Path, embedded: dict[str, bool]
    ) -> None:
        for word in model_words(footprint):
            problem = self.models.check(word.text, owner, embedded, self._folder(library))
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
            self._check_models(linked_library(footprint), footprint, self.board, embedded)

    def _check_orphans(self) -> None:
        """Sheets that somebody may have forgotten to link.

        Earlier versions, empty sheets and those of other projects aren't. Nobody knows it as
        long as a sheet can't be read, which may link others.
        """
        if not self.tree.complete:
            return
        folder = self.root.parent
        reached = {sheet.resolve() for sheet in self.tree.sheets}
        orphans = [
            entry
            for entry in own_entries(folder)
            if entry.suffix == ".kicad_sch"
            and entry.resolve() not in reached
            and not is_earlier_version(entry.relative_to(folder))
            and not _is_empty(entry)
        ]
        if orphans:
            others = map(root_sheet_of, projects_sharing_folder(self.project_file))
            for sheet in others:
                if sheet.is_file():
                    reached.update(read_sheet_tree(sheet).sheets)
            orphans = [entry for entry in orphans if entry.resolve() not in reached]
        for entry in orphans:
            name = entry.relative_to(folder).as_posix()
            message = f"sheet is not reachable from {self.root.name}: {name}"
            self.note("orphaned-sheet", message, entry, "warning", name=name)


def audit_project(root: Path, level: Level = DEFAULT_LEVEL) -> AuditReport:
    """Find parts, pads, sheets and models that will cause trouble on handoff.

    At the ``PORTABLE`` level, KiCad's own footprint libraries may stay outside.
    """
    sheet, notes = root_to_check(root)
    report = _Auditor(sheet, level).run()
    report.findings[:0] = notes
    return report
