"""Whether the parts of a design fit together: symbols, footprints, datasheets, connections.

``core.matching`` judges one symbol on one footprint, and ``core.connections`` what a part leads
to. This module finds the parts, so that each pair is judged once. ``core.verify`` says whether
others have all the files.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from kicad_terrarium.core.connections import check_connections
from kicad_terrarium.core.contacts import is_shell
from kicad_terrarium.core.datasheets import Datasheet, PartNames, read_datasheets
from kicad_terrarium.core.definitions import (
    Definition,
    read_definitions,
)
from kicad_terrarium.core.diodes import cathode_of, is_marked_alike
from kicad_terrarium.core.discover import (
    cached_symbols,
    find_lib_ids,
    footprint_words,
    placed_symbols,
)
from kicad_terrarium.core.extract import SymbolDefinition, pluck_symbols
from kicad_terrarium.core.fingerprints import footprint_fingerprint, symbol_fingerprint
from kicad_terrarium.core.footprints import (
    board_footprint_ids,
    is_outline,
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
from kicad_terrarium.core.known_parts import (
    FEWEST_PINS,
    is_part_number,
    pins_elsewhere,
    pins_of_known_part,
)
from kicad_terrarium.core.library import registered_library, source_definitions
from kicad_terrarium.core.marks import PinEnds, pin_ends, pins_along_a_wire
from kicad_terrarium.core.matching import (
    NO_FOOTPRINT,
    Matcher,
    Pair,
    is_active,
    is_chip_or_transistor,
    listed,
    lost_wires,
    number_order,
    pins_in_words,
    shortened,
    works_both_ways,
)
from kicad_terrarium.core.models import (
    Diagnostic,
    DiagnosticLevel,
    FootprintId,
    PlacedSymbol,
    ResolutionResult,
    ResolvedLibrary,
    by_library,
)
from kicad_terrarium.core.net_names import is_ground_net, is_supply_net, short_name
from kicad_terrarium.core.netlist import Netlist, read_netlist
from kicad_terrarium.core.overlay import Drift
from kicad_terrarium.core.pads import (
    ConnectedPad,
    connected_pads,
    is_mounting_pad,
    is_through_hole,
    names_its_pins,
    pad_nets,
)
from kicad_terrarium.core.parts import Part, soldered_units, whole_parts
from kicad_terrarium.core.pin_names import NamedPin, is_thermal_pad
from kicad_terrarium.core.pin_orders import is_wired_to_fit
from kicad_terrarium.core.polarity import suits_other_way
from kicad_terrarium.core.project import (
    project_file_of,
    read_sheet_tree,
    read_sheets,
    root_to_check,
)
from kicad_terrarium.core.recover import FootprintCopies, Outdated, SymbolCopies
from kicad_terrarium.core.resolve import resolve_library_details
from kicad_terrarium.core.sexpr import Node, SExprError
from kicad_terrarium.core.stock import StockLibraries, stock_libraries
from kicad_terrarium.core.unplaced import (
    is_laid_out,
    is_missing,
    is_test_point,
    nets_for_wires,
)

_ABOUT_PLACED_PADS = {"pin-pad-mismatch", "pad-without-pin"}
_LEFT_TO_SEAL = {
    "edited-kicad-part",
    "external-footprint-library",
    "external-symbol-library",
    "missing-path",
}
_WITHOUT_PADS = {"Simulation_SPICE", "pspice", "power"}
_OFTEN_BESIDE_THE_BOARD = re.compile(r"(J|P|CN|CONN?|SW|M|LS|SPK?|MK|MIC|BT|BAT|TC)\d*\??")
_ROW_OF_PINS = re.compile(r"Pin(Header|Socket)_\d+x\d+", re.IGNORECASE)
_PLUG = re.compile(r"Connector\w*")
_MARK = re.compile(r"Fiducial", re.IGNORECASE)


@dataclass
class AuditReport:
    """``datasheet_parts`` counts the parts that were compared with a datasheet file.

    ``questions`` are what only the datasheet or a look at the footprint can answer. ``updates``
    are parts that are right, but that the library would change if somebody updated them from it.
    ``without_footprint`` are the parts that still need a footprint while most parts aren't on the
    board.
    ``unconnected`` says why the connections weren't checked, if so. ``gone_sheets`` says which
    top-level sheets the project file lists, although they don't exist.
    """

    findings: list[Diagnostic] = field(default_factory=list)
    questions: list[Diagnostic] = field(default_factory=list)
    updates: list[Diagnostic] = field(default_factory=list)
    symbols: int = 0
    datasheet_parts: int = 0
    without_footprint: list[str] = field(default_factory=list)
    unconnected: str = ""
    gone_sheets: tuple[str, ...] = ()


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

    def __init__(self, root: Path) -> None:
        self.root = root
        self.setup = find_setup(root)
        self.tree = read_sheet_tree(root)
        self.report = AuditReport(list(self.tree.problems), gone_sheets=tuple(self.tree.gone))
        self.texts = read_sheets(self.tree)
        self.stock = stock_libraries(kicad_for_sheets(self.texts.values()))
        self.symbols = resolve_library_details(self.setup)
        self.libraries = resolve_library_details(self.setup, table_name="fp-lib-table")
        self.definitions: dict[str, dict[str, SymbolDefinition]] = {}
        self.modules: dict[str, Node] = {}
        self.matcher = Matcher(self.setup)
        self.matches: dict[object, _Match] = {}
        self.disputed: dict[
            tuple[str, str, bool, str, tuple[NamedPin, ...]], list[tuple[str, Path]]
        ] = {}
        self.ends: dict[Path, Mapping[str, PinEnds]] = {}
        self.known_cathodes: dict[tuple[Path, str], str | None] = {}
        self.cathodes: dict[str, str | None] = {}
        self.turned: set[str] = set()
        self.stand_ins: set[str] = set()
        self.functions: dict[str, dict[str, tuple[str, ...]]] = {}
        self.datasheets: dict[str, Datasheet | None] = {}
        self.items: list[PlacedSymbol] = []
        self.names = PartNames(())
        self.not_here: Counter[str] = Counter()
        self.unresolved: dict[str, Path] = {}
        self.undrawn: dict[str, dict[str, Path]] = {}
        self.bare: list[Part] = []
        self.project_file = project_file_of(root)
        self.board = self.project_file.with_suffix(".kicad_pcb")
        self.board_text = ""
        self.placed: dict[tuple[str, str], list[Node]] = {}
        self.there: set[str] = set()
        self.is_laid_out = False
        self.netlist: Future[Netlist | str] = Future()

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
        kept = {"question": self.report.questions, "note": self.report.updates}
        found = Diagnostic(level, message, path, code, row, name)
        kept.get(level, self.report.findings).append(found)

    def run(self) -> AuditReport:
        """Everything about the parts, while KiCad works out what they are connected to."""
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.netlist = pool.submit(self._read_netlist)
            self._check_parts()
            self._check_connections(self.netlist.result())
        return self.report

    def _read_netlist(self) -> Netlist | str:
        """The connections, or why there are none."""
        if not self.tree.complete:
            return "a sheet is missing or can't be read"
        try:
            sheets = {sheet: read_utf8(sheet) for sheet in self.tree.sheets}
            return read_netlist(self.root, self.tree, sheets, rules=False)
        except (OSError, RuntimeError, ValueError) as error:
            return str(error)

    def _check_connections(self, netlist: Netlist | str) -> None:
        if isinstance(netlist, str):
            self.report.unconnected = netlist
            return
        known = self.cathodes, self.turned, self.stand_ins, self.functions
        for level, code, message in check_connections(netlist, *known):
            self.note(code, message, self.root, level)

    def _check_parts(self) -> None:
        kept = {sheet: read_definitions(text) for sheet, text in self.texts.items()}
        placements = whole_parts(
            item for sheet, known in kept.items() for item in self._placements(sheet, known)
        )
        self.names = PartNames(self.items)
        self._read_datasheets()
        self.report.symbols = len(placements)
        self._check_hidden(placements)
        self._read_placed_parts(placements)
        for placement in placements:
            self._look_at_symbol(placement)
            self._check_placement(placement)
            self._compare_with_kicads(placement)
        self._check_matches()
        self._report_disputed()
        self._report_bare()
        self._report_undrawn()
        self._report_unresolved()
        self._report_not_here()
        self._check_edited()
        self._check_updates()
        self._check_moved_pads()
        self._check_board()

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

    def _read_placed_parts(self, placements: list[Part]) -> None:
        """What is on the board already. ``_check_board`` reports one that can't be read."""
        with suppress(ValueError):
            if self.board.is_file():
                self.board_text = read_utf8(self.board)
                self.placed = placed_parts(read_board(self.board_text))
        self.there = {reference for reference, _name in self.placed}
        parts = [part for part in placements if part.definition and part.definition.pins]
        placed = sum(part.item.reference in self.there for part in parts)
        self.is_laid_out = is_laid_out(placed, len(parts))

    def _placed_pads(self, copies: list[Node], pins: Iterable[str]) -> frozenset[str]:
        """The pads that a part has on the board.

        Those that somebody connected there without a pin are fine, so they are left out.
        """
        pads = shared_pads(copies)
        others = connected_pads(self.board_text, copies, pads.difference(pins))
        return pads.difference(pad.name for pad in others if pad.by_hand)

    def _datasheet(self, item: PlacedSymbol) -> Datasheet | None:
        """The file for this part. See ``PartNames`` for its name.

        A file for its order number or value that can't be used isn't replaced by the one for its
        symbol, which may be about another version of the part.
        """
        names = self.names.of(item)
        return next((self.datasheets[name] for name in names if name in self.datasheets), None)

    def _placements(self, sheet: Path, known: dict[str, Definition]) -> Iterator[Part]:
        """The symbols of a sheet that end up on the board."""
        text, places = self.texts[sheet], self.tree.places.get(sheet, ())
        self.items += placed_symbols(text, places)
        if sheet in self.tree.soldered:
            yield from soldered_units(sheet, text, known, self.tree.soldered[sheet])

    def _check_hidden(self, placements: list[Part]) -> None:
        """Libraries here that hide different ones of KiCad's own, which others get instead."""
        for kind, found, used in (
            (FOOTPRINTS, self.libraries, by_library(item.item.footprint for item in placements)),
            (SYMBOLS, self.symbols, by_library(str(item.symbol_id) for item in self.items)),
        ):
            for name in sorted(used.keys() & found.libraries.keys()):
                if self._kicads_own(kind, name) is None:
                    library = found.libraries[name]
                    if hidden := self._hidden_parts(kind, library, used[name]):
                        self._note_hidden(kind, library, hidden)

    def _hidden_parts(
        self, kind: LibraryKind, library: ResolvedLibrary, used: set[str]
    ) -> list[str]:
        """Used parts that others get in another version, from KiCad's library with this name.

        There are none in a copy of KiCad's libraries in a folder of the user's own, because the
        parts in it are the same.
        """
        name, stock = library.entry.nickname, self.stock
        if library.entry.scope == "project":
            return []
        if stock is None or not stock.has_library(kind.stock, name):
            return []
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
        if self.stock is None:
            return
        drawn = list(self.texts.values())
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

        The design is right until somebody does that.

        KiCad's own libraries are large. While a design has the pins of the KiCad here, they
        aren't read.
        """
        copies = SymbolCopies(self.texts, self.tree.places)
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
            newer = [part.block for part in needed.values()]
            found = copies.outdated([symbol], newer)
            if found is None:
                continue
            losing = {part: self._losing(part, found) for part in found.parts}
            for sheet in set(found.parts.values()):
                places = self.tree.places.get(sheet, ())
                for part, pins in pins_along_a_wire(
                    self.texts[sheet], symbol, newer, places
                ).items():
                    losing.get(part, set()).difference_update(pins)
            parts = [part for part, pins in losing.items() if pins]
            if not parts:
                continue
            library = "KiCad's library" if shipped is not None else f"the library {nickname}"
            what = lost_wires(name, library, set[str]().union(*losing.values()), found.pins)
            self.note(
                "symbol-changed",
                f"{shortened(parts)}: {what}{self._way_to_keep(nickname, name)}",
                found.parts[parts[0]],
                "note",
                row=SYMBOLS.stock,
                name=name,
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
        if self._kicads_own(SYMBOLS, nickname) is None or installed.was_edited(nickname, name):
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
                if not drift.moves:
                    continue
                self.note(
                    "footprint-changed",
                    f"{shortened(sorted(set(references), key=number_order))}: {name} has other "
                    f"{listed(drift.contacts)} on the board than in {where}, so updating the "
                    f"footprint would change them{self._way_to_keep_pads(nickname, name)}",
                    self.board,
                    "note",
                    row=FOOTPRINTS.stock,
                    name=name,
                )

    def _way_to_keep_pads(self, nickname: str, name: str) -> str:
        """How to keep the board's version of one of KiCad's own footprints."""
        installed = InstalledLibraries(self.setup, FOOTPRINTS, self.libraries)
        kept = installed.drifted({nickname: [name]}, self.copies)
        return "; kt seal keeps the design's version" if kept else ""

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

    def _module(self, footprint: str) -> Path | None:
        """Where the footprint's file is or would be, or None if no library here has it.

        One that KiCad ships may be missing on this computer.
        """
        try:
            link = FootprintId.parse(footprint)
        except ValueError:
            return None
        library = self.libraries.libraries.get(link.library)
        shipped = self._kicads_own(FOOTPRINTS, link.library)
        if shipped is not None:
            folder = self.setup.share / FOOTPRINTS.stock / f"{shipped}{FOOTPRINTS.suffix}"
        elif library is not None:
            folder = library.path
        else:
            return None
        module = folder / f"{link.name}.kicad_mod"
        ships = shipped is not None and self._kicad_has(FOOTPRINTS, shipped, link.name)
        return module if ships or module.is_file() else None

    def _is_part(self, placement: Part) -> bool:
        """Whether a symbol stands for something with pads, and not for a drawing or a supply."""
        definition = placement.definition
        library = self.setup.kicads_name(placement.item.symbol_id.library)
        if library in _WITHOUT_PADS:
            return False
        return definition is None or (bool(definition.pins) and not definition.is_power)

    def _read_module(self, item: PlacedSymbol, module: Path, *, is_placed: bool) -> str | None:
        """The footprint's text, or None. It says why if the part isn't on the board either."""
        try:
            text = read_utf8(module)
            self.modules[item.footprint] = read_footprint(text)
        except UnicodeError:
            reason = "isn't UTF-8 text"
        except (OSError, ValueError) as error:
            reason = f"can't be read: {error}"
        else:
            return text
        if not is_placed:
            message = f"{item.reference}: {module.name} {reason}"
            self.note("invalid-footprint", message, module)
        return None

    def _keep_without_pads(self, placement: Part) -> None:
        """Remember a part that has no footprint, or one that is nowhere to be found."""
        if placement.item.footprint:
            self.unresolved[placement.item.reference] = placement.sheet
        else:
            self.bare.append(placement)

    def _check_placement(self, placement: Part) -> None:
        """Get a part ready for its comparison, unless there is nothing to compare it with.

        Without a footprint, its pins can still be compared with its datasheet. What is on the
        board already gets made as it is there. Then its library only matters to those who change
        the design, and ``verify`` tells them.
        """
        item, text, copies = placement.item, None, self._copies(placement.item)
        others = self._under_another_name(item) if copies is None else None
        is_placed = copies is not None or others is not None or item.footprint in self.renamed
        named = item.footprint
        module = self._module(item.footprint)
        if module is None:
            if not is_placed and self._is_part(placement):
                self._keep_without_pads(placement)
        elif module.is_file():
            text = self._read_module(item, module, is_placed=is_placed)
            module = module if text is not None else None
        if text is None and others is not None:
            module, copies, named = None, others, ""
        elif text is None and module is not None and copies is None:
            self.not_here[item.footprint] += 1
        has_pads, datasheet = module is not None or copies is not None, self._datasheet(item)
        if not has_pads and datasheet is None:
            return
        definition = placement.definition
        if definition is None:
            self.undrawn.setdefault(item.definition, {})[item.reference] = placement.sheet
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
        named = named or (copies[0].text() if copies else None) or ""
        footprint = _identity(named) if has_pads else NO_FOOTPRINT
        name, pins, unconnected = item.symbol_id.name, definition.pins, definition.unconnected
        library = [read_footprint(text)] if text is not None else []
        if not is_active(item.reference):
            unconnected |= pins.keys() - placement.drawn
            if has_pads and all(map(is_outline, copies or library)) or _MARK.match(footprint.name):
                unconnected |= frozenset(pins)
        placed = self._placed_pads(copies, pins) if copies is not None else None
        known = [*map(pad_names, library), *([placed] if placed is not None else [])]
        lacking = {pin for pads in known for pin in pins.keys() - {*pads}}
        if not lacking <= unconnected:
            reached = frozenset() if is_active(item.reference) else pins.keys() - lacking
            unconnected |= lacking & (self._open_pins(placement) | self._joined(placement, reached))
        for copy in self.renamed.get(item.footprint, ()) if copies is None else ():
            unconnected |= lacking.intersection(pad_names(copy))
        is_measured = datasheet is not None and datasheet.package is not None
        if text is None:
            is_measured |= any(is_thermal_pad(pins[pin]) for pin in lacking)
            more = any(pad not in pins for pad in placed or ())
            is_measured |= more and is_chip_or_transistor(item.reference)
        made = self.copies.as_library_parts(copies or ()) if is_measured else ()
        anode_first = pins.keys() == {"1", "2"} and self._cathode(placement) == "2"
        backwards = anode_first and self._suits_other_way(item, pins)
        redrawn = anode_first and self._has_other_mark(
            copies or [], text or self.matcher.kicads_diode(footprint.name)
        )
        shipped = self._asks_for(item, definition.footprint)
        both_ways = works_both_ways(item.value) or works_both_ways(name)
        kicads = None
        if self._is_kicads_footprint(footprint):
            kicads = pins_of_known_part(self._part_numbers(item), footprint)
        pads = placed if placed is not None else frozenset(known[0]) if known else frozenset()
        is_misnamed = self._is_wired_to_fit(item, pins, footprint)
        of_symbol = both_ways, kicads, is_misnamed, self._is_borrowed(item)
        lost, in_library = lacking - unconnected, pad_names(library[0]) if library else None
        about = self._about_lost(item.reference, pins, lost, pads, in_library, copies or [])
        diode = anode_first, backwards, redrawn
        facts = unconnected, placed, made, *diode, shipped, *of_symbol, *about
        pair = Pair(name, pins, footprint, text, datasheet, *facts)
        if is_misnamed or self.matcher.turns_around(pair):
            self.turned.add(item.reference)
        drawn, source = frozenset(pins.items()), datasheet and datasheet.path
        same = name, drawn, footprint, source, facts
        file = module if module is not None and text is not None else placement.sheet
        self.matches.setdefault(same, _Match(pair, file)).references.append(item.reference)
        self.report.datasheet_parts += datasheet is not None

    def _about_lost(
        self,
        reference: str,
        pins: Mapping[str, str],
        lost: Collection[str],
        pads: Collection[str],
        in_library: Collection[str] | None,
        copies: list[Node],
    ) -> tuple[frozenset[str], tuple[tuple[str, str], ...], frozenset[str], bool]:
        """What ``Pair`` says about pins without a pad, from ``reached`` to ``idle``.

        Only KiCad's netlist can tell, and it doesn't keep parts with the same reference apart. If
        the pin's pad is ``in_library``, the board just has an older footprint. Then the net can
        also come from the schematic, from before the symbol changed. Without the library, that
        can't be ruled out.
        """
        netlist = self.netlist.result()
        nets = self._nets(reference, pins) if lost else None
        if nets is None or isinstance(netlist, str):
            return frozenset(), (), frozenset(), False
        there = {nets.get(pin) for pin in pins if pin in pads}
        reached = frozenset(pin for pin in lost if pin in nets and nets[pin] in there)
        spare = {pad.text() or "" for copy in copies for pad in copy.all("pad")}.difference(pins)
        free = connected_pads(self.board_text, copies, spare)
        by_hand = []
        for pin in sorted(set(lost).difference(pads), key=number_order):
            fitting = (
                pad
                for pad in free
                if short_name(pad.net) == short_name(nets.get(pin, ""))
                and (in_library is None or pin in in_library or self._is_given_by_hand(pad))
                and (is_shell(pin, pins[pin]) or not is_mounting_pad(pad.name))
            )
            if pad := next(fitting, None):
                by_hand.append((pin, pad.name))
                free.remove(pad)
        unused = set()
        for pin in lost:
            others = netlist.parts_on(nets.get(pin, "")) - {reference}
            if not others or (self.is_laid_out and others.isdisjoint(self.there)):
                unused.add(pin)
        return reached, tuple(by_hand), frozenset(unused), not nets

    def _is_given_by_hand(self, pad: ConnectedPad) -> bool:
        """Whether it is sure that somebody gave a pad its net on the board.

        No pin leads to a pad without a number, so its net never comes from the schematic.
        """
        return pad.by_hand and (not pad.name or names_its_pins(self.board_text))

    def _nets(self, reference: str, pins: Iterable[str]) -> dict[str, str] | None:
        """The net of each connected pin of a part, or None if KiCad's netlist can't tell."""
        netlist = self.netlist.result()
        if isinstance(netlist, str) or reference in netlist.doubled:
            return None
        part = netlist.parts.get(reference)
        if part is None or any(f"{reference}.{pin}" in netlist.lost for pin in pins):
            return None
        return {pin.number: pin.net for pin in part.pins if pin.net}

    def _suits_other_way(self, item: PlacedSymbol, pins: Iterable[str]) -> bool:
        """Whether the connections of a diode suit pin 2 as its anode. See ``suits_other_way``."""
        nets = self._nets(item.reference, pins) or {}
        kind = f"{item.symbol_id} {item.value} {item.footprint}"
        return suits_other_way(kind, nets.get("1", ""), nets.get("2", ""))

    def _is_wired_to_fit(
        self, item: PlacedSymbol, pins: Mapping[str, str], footprint: FootprintId
    ) -> bool:
        """Whether only the names of a transistor's legs are wrong. See ``is_wired_to_fit``."""
        if self.matcher.wrong_order(pins, footprint) is None:
            return False
        nets = self._nets(item.reference, pins) or {}
        low = {pin for pin, net in nets.items() if is_ground_net(net)}
        high = {pin for pin, net in nets.items() if is_supply_net(net)}
        kind = f"{item.symbol_id.name} {item.value} {item.fields.get('description', '')}"
        return is_wired_to_fit(kind, pins, self.matcher.original(footprint).name, low, high)

    def _look_at_symbol(self, placement: Part) -> None:
        """Remember what the connections of a part can't tell. See ``check_connections``."""
        item, definition = placement.item, placement.definition
        if definition is None:
            return
        self.functions[item.reference] = definition.functions
        if len(definition.pins) == 2:
            self.cathodes[item.reference] = self._cathode(placement)
        asked = definition.footprint or ""
        if asked and _ROW_OF_PINS.search(item.footprint) and not _ROW_OF_PINS.search(asked):
            self.stand_ins.add(item.reference)

    def _cathode(self, placement: Part) -> str | None:
        """The pin at the cathode, if the part is a diode. See ``cathode_of``."""
        key = placement.sheet, placement.item.definition
        if key not in self.known_cathodes:
            text = self.texts[placement.sheet]
            found = [symbol for name, symbol in cached_symbols(text) if name == key[1]]
            self.known_cathodes[key] = (
                cathode_of(text[found[-1].start : found[-1].end]) if found else None
            )
        return self.known_cathodes[key]

    def _compare_with_kicads(self, placement: Part) -> None:
        """Look for the part in KiCad's own library, unless its datasheet has the last word."""
        item, definition = placement.item, placement.definition
        if definition is None or definition.mapped or item.remapped or self._datasheet(item):
            return
        footprint = _identity(item.footprint)
        if not footprint.name or self.matcher.wrong_order(definition.pins, footprint):
            return
        names, is_kicads = self._part_numbers(item), self._is_kicads_footprint(footprint)
        found = pins_elsewhere(
            names,
            definition.pins,
            footprint,
            is_kicads=is_kicads,
            through_hole=not is_kicads and self._is_through_hole(item),
        )
        if found is not None:
            part, swapped = found
            is_chip = len(part.pins) > FEWEST_PINS
            other = self._another_part(item, names) if is_chip else ""
            key = item.symbol_id.name, part.name, is_chip, other, swapped
            self.disputed.setdefault(key, []).append((item.reference, placement.sheet))

    def _is_through_hole(self, item: PlacedSymbol) -> bool:
        """Whether a part goes through the board, going by the board or else by its library."""
        known = [*(self._copies(item) or ()), self.modules.get(item.footprint)]
        return known[0] is not None and is_through_hole(known[0])

    def _is_kicads_footprint(self, footprint: FootprintId) -> bool:
        library = self._kicads_own(FOOTPRINTS, footprint.library)
        return library is not None and self._kicad_has(FOOTPRINTS, library, footprint.name)

    def _part_numbers(self, item: PlacedSymbol) -> list[str]:
        """What names the part to buy, the best name first.

        The symbol only counts if nothing else says another part. A shop's number says nothing
        about that if the maker's number or the value is the name of the symbol.
        """
        symbol = item.symbol_id.name.casefold()
        names = [name for name in self.names.alone(item) if is_part_number(name)]
        if names[:1] == [symbol]:
            return names
        others = [name for name in names if name != symbol]
        if not others or any(symbol.startswith(name) or symbol in name for name in others):
            others.append(symbol)
        return others

    def _is_borrowed(self, item: PlacedSymbol) -> bool:
        """Whether somebody took a symbol for another part than the one it is named after."""
        names = self._part_numbers(item)
        is_named = item.symbol_id.name.casefold() in names
        return not is_named or bool(self._another_part(item, names))

    def _another_part(self, item: PlacedSymbol, names: list[str]) -> str:
        """The value, if only the symbol says which part it is, and the value something else.

        Somebody may have changed a symbol into another part then, and only given it a new value.
        """
        symbol, value = item.symbol_id.name.casefold(), item.value.strip()
        is_same = value.casefold() in symbol or symbol in value.casefold()
        return "" if names != [symbol] or is_same or value == "~" else value

    def _report_disputed(self) -> None:
        """One message for each symbol. Transistors with three pins differ between makers."""
        for (symbol, name, is_chip, other, swapped), parts in self.disputed.items():
            references = sorted((reference for reference, _sheet in parts), key=number_order)
            message = (
                f"{shortened(references)}: the symbol {symbol} has other pins than KiCad's own "
                f"{name}: {pins_in_words(swapped, 'there')}. "
            )
            if other:
                message += f"Is {other} another part?"
            else:
                message += "One of the two is wrong, and only the datasheet says which"
            is_sure = is_chip and not other
            self.note("pins-elsewhere", message, parts[0][1], "error" if is_sure else "question")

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
        can be one of them. A drawing on the board can have no link, which says nothing.
        """
        known = {item.reference for item in self.items}
        return {
            name: copies
            for (part, name), copies in self.placed.items()
            if name and part not in known
        }

    def _copies(self, item: PlacedSymbol) -> list[Node] | None:
        """The part's footprints on the board, also if they don't say which library they are from.

        Scripts often leave the library out, on the board or in the schematic. If the schematic
        names no footprint, the one with the part's reference counts.
        """
        _library, linked, name = item.footprint.partition(":")
        if not linked:
            return self._under_another_name(item)
        return self.placed.get((item.reference, item.footprint)) or self.placed.get(
            (item.reference, name)
        )

    def _under_another_name(self, item: PlacedSymbol) -> list[Node] | None:
        """The footprint with the part's reference on the board, if there is exactly one."""
        found = self.called.get(item.reference, [])
        return found[0] if len(found) == 1 else None

    @cached_property
    def called(self) -> dict[str, list[list[Node]]]:
        """The board's footprints by their reference, apart for each link."""
        found: dict[str, list[list[Node]]] = {}
        for (reference, _name), copies in self.placed.items():
            found.setdefault(reference, []).append(copies)
        return found

    def _has_other_mark(self, copies: list[Node], text: str) -> bool:
        """Whether a diode may have its mark at another pad on the board than in the library."""
        if not text:
            return False
        texts = (self.board_text[copy.start : copy.end] for copy in copies)
        return not all(is_marked_alike(copy, text) for copy in texts)

    def _ends(self, placement: Part) -> Iterator[PinEnds]:
        """What is at the pins of a part, in each sheet that has a unit of it."""
        for sheet in {sheet for sheet, _name in placement.copies}:
            if sheet not in self.ends:
                self.ends[sheet] = pin_ends(self.texts[sheet], self.tree.places.get(sheet, ()))
            yield self.ends[sheet].get(placement.item.reference, PinEnds())

    def _joined(self, placement: Part, reached: Collection[str]) -> set[str]:
        """The pins that lie on one that is ``reached``. KiCad connects the two in the sheet."""
        return {
            pin
            for ends in self._ends(placement)
            for pin, same in ends.stacked.items()
            if not same.isdisjoint(reached)
        }

    def _open_pins(self, placement: Part) -> set[str]:
        """The pins that lead nowhere in the design.

        A sheet shows what is attached to a pin. Only KiCad's netlist says whether that leads to
        another part. While nothing at all is attached to a part, somebody still has to wire it.
        Then only those count that are marked as not connected.
        """
        drawn, crossed, joined = set[str](), set[str](), set[str]()
        for ends in self._ends(placement):
            drawn |= ends.drawn
            crossed |= ends.crossed
            joined |= ends.joined
        netlist, reference = self.netlist.result(), placement.item.reference
        if joined and not isinstance(netlist, str) and reference in netlist.parts:
            if reference not in netlist.doubled:
                pins = netlist.parts[reference].pins
                known = [pin for pin in pins if f"{reference}.{pin.number}" not in netlist.lost]
                joined -= {pin.number for pin in known if not pin.net}
                return drawn - joined
        return (drawn if joined else crossed) - joined

    def _check_matches(self) -> None:
        """Judge each symbol on its footprint, and say the same about several parts only once."""
        told: dict[tuple[DiagnosticLevel, str, str, str, str], tuple[Path, list[str]]] = {}
        for match in self.matches.values():
            datasheet, used = match.pair.datasheet, match.pair.footprint
            references = sorted(match.references, key=number_order)
            try:
                problems = list(self.matcher.check(match.pair, references))
            except SExprError as error:
                message = f"{listed(references)}: {match.file.name}: {error}"
                self.note("invalid-footprint", message, match.file)
                continue
            for level, code, message in problems:
                path, name = match.file, used.name if level == "note" else ""
                if code == "footprint-changed":
                    match.update_disconnects = True
                    message += self._way_to_keep_pads(used.library, used.name)
                if datasheet is not None and datasheet.shown in message:
                    path = datasheet.path
                elif match.pair.placed is not None and code in _ABOUT_PLACED_PADS:
                    path = self.board
                same = level, code, message, FOOTPRINTS.stock if name else "", name
                told.setdefault(same, (path, []))[1].extend(references)
        for (level, code, message, row, name), (path, references) in told.items():
            parts = listed(sorted(references, key=number_order))
            self.note(code, f"{parts}: {message}", path, level, row=row, name=name)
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

    def _report_bare(self) -> None:
        """Parts without a footprint, which somebody forgot, or which are wired to the board.

        While most parts aren't on the board, their footprints are still to be chosen.
        """
        bare = {placement.item.reference: placement for placement in self.bare}
        if not self.is_laid_out:
            self.report.without_footprint += bare
            return
        netlist = self.netlist.result() if bare else ""
        known = {item.reference for item in self.items}
        for_wires = nets_for_wires(self.board_text, self.placed, known) if bare else set()
        probed, asked = {}, {}
        for reference, placement in bare.items():
            symbol, sheet = placement.item.symbol_id, placement.sheet
            library = self.setup.kicads_name(symbol.library)
            if is_test_point(reference, f"{library}:{symbol.name}"):
                probed[reference] = sheet
            elif (
                isinstance(netlist, str)
                or _PLUG.fullmatch(library)
                or _OFTEN_BESIDE_THE_BOARD.fullmatch(reference)
                or not is_missing(reference, netlist, self.there, for_wires)
            ):
                asked[reference] = sheet
            else:
                message = f"{reference} ({symbol}) has no footprint [{sheet.name}]"
                self.note("unassigned-footprint", message, sheet, row=sheet.name, name=reference)
        self._note_bare(
            "error",
            probed,
            "If it isn't meant to be a pad on the board",
            "If they aren't meant to be pads on the board",
        )
        self._note_bare(
            "question",
            asked,
            "Does it belong on the board? If not",
            "Do they belong on the board? If not",
        )

    def _note_bare(
        self, level: DiagnosticLevel, parts: Mapping[str, Path], one: str, several: str
    ) -> None:
        """One message for parts without a footprint, and when to leave them off the board."""
        if not parts:
            return
        names = sorted(parts, key=number_order)
        have, unless, their = ("has", one, "its") if len(names) == 1 else ("have", several, "their")
        self.note(
            "unassigned-footprint",
            f"{shortened(names)} {have} no footprint. {unless}, tick 'Exclude from board' in "
            f"{their} properties",
            parts[names[0]],
            level,
        )

    def _report_undrawn(self) -> None:
        """Parts that couldn't be checked, because their sheet lacks its copy of the symbol."""
        sheets = {name: sheet for parts in self.undrawn.values() for name, sheet in parts.items()}
        names = sorted(sheets, key=number_order)
        if not names:
            return
        one, [symbol, *others] = len(names) == 1, self.undrawn
        self.note(
            "missing-cache-symbol",
            f"{shortened(names)} {'was' if one else 'were'}n't checked, because "
            f"{'its' if one else 'their'} {'sheet has' if one else 'sheets have'} no copy of "
            f"{'their symbols' if others else f'the symbol {symbol}'}. KiCad can't draw or connect "
            f"{'it' if one else 'them'}",
            sheets[names[0]],
            "warning",
        )

    def _report_unresolved(self) -> None:
        """Parts that couldn't be compared, because their footprints are nowhere to be found."""
        names = sorted(self.unresolved, key=number_order)
        if not names:
            return
        one = len(names) == 1
        its, be = ("its", "is") if one else ("their", "are")
        self.note(
            "unchecked-footprints",
            f"{shortened(names)} {'was' if one else 'were'}n't compared with {its} pads, because "
            f"{its} footprint{'' if one else 's'} {be}n't here. kt verify says what is missing",
            self.unresolved[names[0]],
            "warning",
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

    def _check_board(self) -> None:
        if not self.board.is_file():
            return
        try:
            read_board(read_utf8(self.board))
        except ValueError as error:
            self.note("invalid-board", f"cannot read {self.board.name}: {error}", self.board)


def _identity(footprint: str) -> FootprintId:
    """The footprint that a part names. If KiCad can't read the name, it belongs to no library."""
    try:
        return FootprintId.parse(footprint)
    except ValueError:
        return FootprintId("", footprint.partition(":")[2] or footprint)


def audit_project(root: Path) -> AuditReport:
    """Find parts whose symbol, footprint, datasheet and connections don't fit together."""
    sheet, notes = root_to_check(root)
    report = _Auditor(sheet).run()
    report.findings[:0] = notes
    return report


def mistakes_to_seal(root: Path) -> list[Diagnostic]:
    """What is wrong with a design and still will be once it is sealed, or why nobody knows.

    Some of what ``audit`` finds is left out, because a seal repairs it or says it itself.
    """
    try:
        findings = audit_project(root).findings
    except (OSError, ValueError) as error:
        return [Diagnostic("error", f"kt audit stopped: {error}", root, "invalid-project")]
    return [
        finding
        for finding in findings
        if finding.level == "error" and finding.code not in _LEFT_TO_SEAL
    ]
