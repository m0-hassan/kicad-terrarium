"""A project's circuit in short form: every part, and what each of its pins leads to.

A netlist has the pins of each net, so its reader has to look up the other end of every resistor.
Here the text goes on through a part with two pins, as in "R3 10k > R4 1k > GND".
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from kicad_terrarium.core.definitions import pins_of
from kicad_terrarium.core.discover import read_schematic
from kicad_terrarium.core.extract import pluck_symbols
from kicad_terrarium.core.fingerprints import fingerprints_on_board
from kicad_terrarium.core.footprints import board_footprints, read_board
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.kicad import find_setup
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS
from kicad_terrarium.core.library import registered_library, source_definitions
from kicad_terrarium.core.matching import number_order, pads_in_words, pins_in_words
from kicad_terrarium.core.netlist import Netlist, NetPart, PinPlace, is_unnamed, read_netlist
from kicad_terrarium.core.overlay import compare_pads
from kicad_terrarium.core.pads import read_pads
from kicad_terrarium.core.parity import board_differences
from kicad_terrarium.core.pin_names import compare_pins
from kicad_terrarium.core.placement import PlacedFootprint, board_facts
from kicad_terrarium.core.project import read_sheet_tree
from kicad_terrarium.core.recover import SymbolCopies
from kicad_terrarium.core.stock import KICAD_VERSIONS, stock_libraries, symbol_fingerprints

_AN_END = re.compile(
    r"(J|P|X|CN|CON|CONN|BT|BAT|B|K|RLY|U|IC|Q|T|TP|H|MH|A|M|MOD)[\d_?]", re.IGNORECASE
)
_ONLY_A_NUMBER = re.compile(r"~?|(Pin_)?\w?\d+")
_A_SUPPLY = re.compile(r"(.*/)?([AD]?GND.*|\+?\d+V\d*.*|\+.+|VCC.*|VDD.*|VBUS|VSS.*|VEE.*|VBAT.*)")
_EITHER_WAY_ROUND = re.compile(r"(R|C|L|F|FB|S|SW|JP|TH|RT|NT|Y)[\d_?]", re.IGNORECASE)
_WITH_A_PLUS_SIDE = re.compile(r"CP_|C_Elec|.*Tantal")
_DIRECTIONS = {
    "input": " (in)",
    "output": " (out)",
    "tri_state": " (out)",
    "open_collector": " (out)",
    "open_emitter": " (out)",
}
_A_LONG_NET = 9
_SHOWN = 8
_MOST_DIFFERENCES = 20
_LONGEST_NOTES = 1500


@dataclass(frozen=True)
class Block:
    """A few lines about one part, or about several with something in common."""

    title: str
    note: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class CircuitReport:
    root: Path
    netlist: Netlist
    notes: Mapping[str, str]
    written: tuple[str, ...]
    differences: tuple[str, ...] | None
    facts: tuple[str, ...]
    blocks: tuple[Block, ...]

    def text(self) -> str:
        """Everything as plain text, for an agent."""
        lines = list(self.facts)
        for block in self.blocks:
            lines.append(block.title + (f" ({block.note})" if block.note else ""))
            lines += (f"  {line}" for line in block.lines)
        return "\n".join(lines)


def _some(items: Collection[str], most: int, between: str = ", ") -> str:
    more = len(items) - most
    return between.join(list(items)[:most]) + (f" and {more} more" if more > 0 else "")


def _alike(items: Iterable[str]) -> str:
    """A list in which things with the same words after their name share them.

    "C1 100n > GND" and "C2 100n > GND" become "C1 C2 100n > GND".
    """
    names: dict[str, list[str]] = defaultdict(list)
    for item in items:
        name, _space, words = item.partition(" ")
        names[words].append(name)
    return ", ".join(
        f"{' '.join(found)} {words}" if words else ", ".join(found)
        for words, found in names.items()
    )


def _by_reference(references: Iterable[str]) -> list[str]:
    return sorted(references, key=number_order)


def _pin_name(written: str) -> str:
    """A pin's name without KiCad's markup, or nothing if it only repeats the number."""
    if _ONLY_A_NUMBER.fullmatch(written):
        return ""
    lowered = re.sub(r"[_^]\{([^}]*)\}", r"\1", written.replace("{slash}", "/"))
    return re.sub(r"~\{([^}]*)\}", r"~\1", lowered)


class _Drawing:
    """Puts a netlist into words."""

    def __init__(self, netlist: Netlist, notes: Mapping[str, str]) -> None:
        self.parts, self.nets, self.notes = netlist.parts, netlist.nets, notes
        self.labels = netlist.labels
        self.supplies = {
            net
            for net, pins in self.nets.items()
            if len(pins) >= _A_LONG_NET or _A_SUPPLY.fullmatch(net)
        }
        self.told: set[str] = set()

    @staticmethod
    def leads_on(part: NetPart) -> bool:
        """Whether a reader goes through this part to its other end, as through a resistor."""
        return len(part.pins) == 2 and not (
            _AN_END.match(part.reference) or part.symbol.startswith("Connector")
        )

    def _side(self, part: NetPart, number: str) -> str:
        """Which end of a part this is, unless it doesn't matter."""
        if name := _pin_name(part.pins[number].name):
            return name
        if part.symbol.partition(":")[2].startswith(("C_Polarized", "CP")):
            return "+" if number == "1" else "-"
        polarized = _WITH_A_PLUS_SIDE.match(part.footprint.rpartition(":")[2])
        return "" if _EITHER_WAY_ROUND.match(part.reference) and not polarized else number

    @staticmethod
    def titled(part: NetPart, side: str = "") -> str:
        words = f"{part.reference}{side and f'.{side}'} {part.value}".removesuffix("~").rstrip()
        return words if part.fitted else f"{words} (DNP)"

    def _pin(self, place: PinPlace) -> str:
        reference, number = place
        part = self.parts[reference]
        words = f"{reference}.{number} {_pin_name(part.pins[number].name)}".rstrip()
        return words + _DIRECTIONS.get(part.pins[number].kind, "")

    def _through(self, place: PinPlace, seen: frozenset[str] = frozenset()) -> str:
        """A part with two pins, entered at one of them, and what it leads to."""
        reference, number = place
        part = self.parts[reference]
        self.told.add(reference)
        far = next(other for other in part.pins if other != number)
        net = part.pins[far].net
        words = self.titled(part, self._side(part, number))
        others = [other for other in self.nets.get(net, ()) if other != (reference, far)]
        if net and not is_unnamed(net):
            return f"{words} > {self.labels[net]}"
        if not others:
            return f"{words} > open"
        if len(others) == 1 and others[0][0] not in seen:
            if self.leads_on(self.parts[others[0][0]]):
                return f"{words} > {self._through(others[0], seen | {reference})}"
        return f"{words} > {_some([self._pin(other) for other in others], _SHOWN, ' & ')}"

    def _leads(self, net: str, part: NetPart) -> str:
        """What else is on a net of this part."""
        others = sorted(self.nets[net], key=lambda place: number_order(place[0]))
        found = (
            self._through(place, frozenset({part.reference}))
            if self.leads_on(self.parts[place[0]])
            else self._pin(place)
            for place in others
            if place[0] != part.reference
        )
        return _alike(found) or "nothing else"

    def part(self, part: NetPart) -> Block:
        joined: dict[str, list[str]] = defaultdict(list)
        unused = []
        for number in _by_reference(part.pins):
            pin = part.pins[number]
            alone = is_unnamed(pin.net) and len(self.nets[pin.net]) < 2
            words = f"{number} {_pin_name(pin.name)}".rstrip()
            if not pin.net or alone:
                unused.append(words)
            else:
                joined[pin.net].append(words + _DIRECTIONS.get(pin.kind, ""))
        lines = []
        for net, pins in joined.items():
            line = _alike(pins) + ("" if is_unnamed(net) else f" = {self.labels[net]}")
            lines.append(line if net in self.supplies else f"{line}: {self._leads(net, part)}")
        if unused:
            lines.append(f"open: {_alike(unused)}")
        footprint = part.footprint.rpartition(":")[2] or "no footprint"
        return Block(
            f"{self.titled(part)}, {footprint}", self.notes.get(part.reference, ""), tuple(lines)
        )

    def _supply(self, net: str) -> str:
        """What is on a supply besides the supply pins of chips."""
        pins, small = [], []
        for place in sorted(self.nets[net], key=lambda place: number_order(place[0])):
            part = self.parts[place[0]]
            if self.leads_on(part):
                small.append(self._through(place))
            elif part.pins[place[1]].kind != "power_in":
                pins.append(self._pin(place))
        return f"{self.labels[net]}: {_alike(pins + small) or 'only supply inputs'}"

    def blocks(self) -> Iterator[Block]:
        several = len({part.sheet for part in self.parts.values()}) > 1
        single = []
        ordered = sorted(
            self.parts.values(), key=lambda part: (part.sheet, number_order(part.reference))
        )
        sheet = None
        for part in ordered:
            if len(part.pins) == 1:
                net = next(iter(part.pins.values())).net
                single.append(f"{self.titled(part)} = {self.labels.get(net, 'open')}")
            elif part.pins and not self.leads_on(part):
                block = self.part(part)
                if several and part.sheet != sheet:
                    yield Block(f"Sheet {part.sheet}", "", ())
                sheet = part.sheet
                yield block
        if supplies := sorted(net for net in self.supplies if "GND" not in net):
            lines = tuple(map(self._supply, supplies))
            yield Block("Supplies and other long nets", "", lines)
        if rest := [part for part in ordered if self._is_left(part)]:
            yield Block("Parts between two other nets", "", tuple(map(self._between, rest)))
        if single:
            yield Block("Parts with one pin", "", (", ".join(single),))

    def _is_left(self, part: NetPart) -> bool:
        return self.leads_on(part) and part.reference not in self.told

    def _between(self, part: NetPart) -> str:
        ends = (
            f"{self._side(part, number)} {self.labels.get(pin.net, 'open')}".strip()
            for number, pin in part.pins.items()
        )
        return f"{self.titled(part)}: {', '.join(ends)}"


def _written(sheets: Iterable[str]) -> tuple[str, ...]:
    """What somebody wrote beside the parts, each text once and on one line."""
    texts = (
        " ".join((form.text() or "").replace("\\n", " ").split())
        for sheet in sheets
        for form in read_schematic(sheet).all("text", "text_box")
    )
    return tuple(dict.fromkeys(text for text in texts if len(text) > 2))


def _other_pins(blocks: Iterable[str], folder: Path, symbol: str) -> str | None:
    """What is different about the pins of one of KiCad's symbols, or None if KiCad lacks it here.

    Older versions of KiCad had some pins under another name or of another type. That is no reason
    to look at them again.
    """
    library, _colon, name = symbol.partition(":")
    places = (folder / f"{library}{suffix}" for suffix in (SYMBOLS.suffix, SYMBOLS.unpacked_suffix))
    file = next((place for place in places if place.exists()), None)
    if file is None:
        return None
    needed, missing = pluck_symbols(source_definitions(registered_library(library, file)), {name})
    if missing:
        return None
    kicads = pins_of(part.block for part in needed.values())
    for block in blocks:
        found = compare_pins(pins_of([block]), kicads)
        if found.swapped:
            return pins_in_words(found.swapped, "there")
        if numbers := found.missing + found.extra:
            return f"only one of the two has {', '.join(sorted(numbers, key=number_order))}"
    return ""


def _other_pads(board: str, footprint: str, kicads: Path) -> str:
    """What is different about the pads that a footprint of KiCad's has on this board.

    Older versions of KiCad had pads of another shape. They hold the part as well.
    """
    wanted = read_pads(read_utf8(kicads))
    facts, name = board_facts(board), footprint.partition(":")[2]
    for copy in board_footprints(read_board(board)):
        if copy.text() == footprint:
            part = PlacedFootprint(board[copy.start : copy.end], name, facts).library_part()
            if (found := compare_pads(read_pads(part), wanted)).wrong:
                return pads_in_words(found)
    return ""


def _not_kicads(
    root: Path, netlist: Netlist, sheets: Mapping[Path, str], board: str
) -> dict[str, str]:
    """What isn't KiCad's own at each part: its symbol, its footprint, or both."""
    copies = SymbolCopies(sheets)
    lists = [listed for version in KICAD_VERSIONS if (listed := stock_libraries(version))]
    symbols = {}
    share = find_setup(root).share
    for symbol in copies:
        known = symbol_fingerprints(*symbol.split(":", 1))
        if not known:
            symbols[symbol] = f"symbol {symbol}"
        elif not copies.fingerprints(symbol) <= known:
            pins = _other_pins(copies.blocks(symbol), share / SYMBOLS.stock, symbol)
            if pins is None:
                symbols[symbol] = "symbol perhaps with other pins than KiCad's"
            elif pins:
                symbols[symbol] = f"symbol with other pins than KiCad's: {pins}"
    footprints = {}
    for footprint in {part.footprint for part in netlist.parts.values() if part.footprint}:
        library, _colon, name = footprint.partition(":")
        known = set[str]().union(
            *(listed.fingerprints("footprints", library, name) for listed in lists)
        )
        placed = fingerprints_on_board(board, footprint) if board else set()
        if not known:
            footprints[footprint] = f"footprint from {library}"
        elif not placed <= known:
            file = share / FOOTPRINTS.stock / f"{library}.pretty/{name}.kicad_mod"
            if not file.is_file():
                footprints[footprint] = "footprint perhaps with other pads than KiCad's"
            elif other := _other_pads(board, footprint, file):
                footprints[footprint] = f"footprint with other pads than KiCad's: {other}"
    notes = {}
    for reference, part in netlist.parts.items():
        if own := [*filter(None, (symbols.get(part.symbol), footprints.get(part.footprint)))]:
            notes[reference] = " and ".join(own)
    return notes


def _facts(
    netlist: Netlist,
    sheets: int,
    notes: Mapping[str, str] | str,
    differences: list[str] | None,
    written: tuple[str, ...],
) -> Iterator[str]:
    yield f"{len(netlist.parts)} parts on {sheets} sheet{'s' * (sheets != 1)}."
    if isinstance(notes, str):
        yield f"Not compared with KiCad's libraries: {notes}."
    elif netlist.parts:
        placed = sum(bool(part.footprint) for part in netlist.parts.values())
        symbols = len(netlist.parts) - sum("symbol " in note for note in notes.values())
        footprints = placed - sum("footprint " in note for note in notes.values())
        yield (
            f"Compared with KiCad's libraries: {symbols} of {len(netlist.parts)} symbols have"
            " KiCad's pins"
            + (f", and {footprints} of {placed} footprints KiCad's pads." if placed else ".")
            + " The others have a note." * bool(notes)
        )
        if not placed:
            yield "No part has a footprint yet."
    if differences is None:
        yield "There are no parts on a board yet."
    elif differences:
        found = _some(differences, _MOST_DIFFERENCES, "; ")
        yield f"Compared with the board, which differs: {found}."
    else:
        yield (
            "Compared with the board: it has the same parts, and every pad is on the net of its"
            " pin."
        )
    if netlist.findings is None:
        yield "KiCad's rule check (ERC) gave no result."
    elif not netlist.findings:
        yield "KiCad's rule check (ERC) finds nothing."
    else:
        kinds: dict[str, list[str]] = defaultdict(list)
        for finding in netlist.findings:
            kinds[f"{finding.message} ({finding.level})"].append(" with ".join(finding.places))
        yield "KiCad's rule check (ERC) finds:"
        for kind, places in kinds.items():
            yield f"  {kind}: {_some(places, _SHOWN)}"
    if written:
        text = " | ".join(written)
        yield f"Texts on the sheets: {text[:_LONGEST_NOTES]}{'...' * (len(text) > _LONGEST_NOTES)}"


def _small_parts(drawing: _Drawing) -> Iterator[str]:
    """The notes of the parts that have no block of their own."""
    alike: dict[str, list[str]] = defaultdict(list)
    for reference in _by_reference(drawing.notes):
        part = drawing.parts[reference]
        if drawing.leads_on(part) or len(part.pins) == 1:
            alike[drawing.notes[reference]].append(reference)
    for note, references in list(alike.items())[:_SHOWN]:
        yield f"{note}: {_some(references, _SHOWN, ' ')}"
    if len(alike) > _SHOWN:
        yield f"and {len(alike) - _SHOWN} other kinds"


def describe_circuit(root: Path, wanted: Collection[str] = ()) -> CircuitReport:
    """The circuit of a project, or only the parts with these references."""
    tree = read_sheet_tree(root)
    if not tree.complete:
        raise ValueError(tree.problems[0].message)
    sheets = {sheet: read_utf8(sheet) for sheet in tree.sheets}
    netlist = read_netlist(root, sheets, tree.links)
    if unknown := [name for name in wanted if name not in netlist.parts]:
        raise ValueError(f"{root.stem} has no part {' or '.join(unknown)}")
    file = root.with_suffix(".kicad_pcb")
    board = read_utf8(file) if file.is_file() else ""
    differences = board_differences(netlist, board) if board else None
    try:
        notes: Mapping[str, str] | str = _not_kicads(root, netlist, sheets, board)
    except ValueError as error:
        notes = str(error)
    known = {} if isinstance(notes, str) else notes
    written = _written(sheets.values())
    drawing = _Drawing(netlist, known)
    if wanted:
        facts: tuple[str, ...] = ()
        blocks = tuple(drawing.part(netlist.parts[name]) for name in _by_reference(wanted))
    else:
        facts = tuple(_facts(netlist, len(sheets), notes, differences, written))
        blocks = tuple(drawing.blocks())
        if small := tuple(_small_parts(drawing)):
            blocks += (Block("Small parts that aren't exactly KiCad's own", "", small),)
    found = None if differences is None else tuple(differences)
    return CircuitReport(root, netlist, known, written, found, facts, blocks)
