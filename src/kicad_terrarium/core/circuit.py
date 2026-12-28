"""A project's circuit in short form: every part, and what each of its pins leads to.

A netlist has the pins of each net, so its reader has to look up the other end of every resistor.
Here the text goes on through a part with two pins, as in "R3 10k > R4 1k > GND".
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from itertools import chain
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
from kicad_terrarium.core.models import Diagnostic
from kicad_terrarium.core.net_names import is_unnamed
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin, Place, read_netlist
from kicad_terrarium.core.overlay import compare_pads
from kicad_terrarium.core.pads import read_pads
from kicad_terrarium.core.parity import board_differences
from kicad_terrarium.core.pin_names import compare_pins
from kicad_terrarium.core.placement import PlacedFootprint, board_facts
from kicad_terrarium.core.project import (
    project_file_of,
    read_sheet_tree,
    root_to_check,
    with_every_use,
)
from kicad_terrarium.core.recover import SymbolCopies
from kicad_terrarium.core.stock import KICAD_VERSIONS, stock_libraries, symbol_fingerprints

_AN_END = re.compile(
    r"(J|P|X|CN|CON|CONN|BT|BAT|B|K|RLY|U|IC|Q|T|TP|H|MH|A|M|MOD)[\d_?]", re.IGNORECASE
)
_ONE_OF_TWO_ENDS = re.compile(r"\w?\d+")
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
_MOST_NAMES = 200
_LONGEST_NOTES = 1500


@dataclass(frozen=True)
class Block:
    """A few lines about one part, or about several parts or nets with something in common.

    With these ``names`` somebody can ask for them again.
    """

    title: str
    note: str
    lines: tuple[str, ...]
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class CircuitReport:
    """``remarks`` say why this may not be the whole circuit.

    ``shown`` has the parts that somebody asked for, also by the name of a net that they are on.
    """

    root: Path
    netlist: Netlist
    notes: Mapping[str, str]
    written: tuple[str, ...]
    differences: tuple[str, ...] | None
    remarks: tuple[str, ...]
    facts: tuple[str, ...]
    blocks: tuple[Block, ...]
    shown: frozenset[str] | None = None

    def text(self, longest: int | None = None) -> str:
        """Everything as plain text, for an agent. The last line names what makes it too long."""
        found = ["\n".join(self.facts)] if self.facts else []
        left: list[str] = []
        for block in self.blocks:
            title = block.title + (f" ({block.note})" if block.note else "")
            written = "\n".join((title, *(f"  {line}" for line in block.lines)))
            fits = longest is None or len("\n".join((*found, written))) <= longest
            if fits or not block.names:
                found.append(written)
            else:
                left += block.names
        if left:
            found.append(
                f"Left out, because the answer would be too long: {_some(left, _MOST_NAMES)}."
                ' Ask for what you need of it with "parts".'
            )
        return "\n".join(found)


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


def _name(pin: Pin) -> str:
    """A pin's name without KiCad's markup, or nothing if it only repeats the number."""
    if pin.name in {"", "~", pin.number, f"Pin_{pin.number}"}:
        return ""
    lowered = re.sub(r"[_^]\{([^}]*)\}", r"\1", pin.name.replace("{slash}", "/"))
    return re.sub(r"~\{([^}]*)\}", r"~\1", lowered)


class _Drawing:
    """Puts a netlist into words."""

    def __init__(self, netlist: Netlist, notes: Mapping[str, str]) -> None:
        self.parts, self.nets, self.notes = netlist.parts, netlist.nets, notes
        self.labels, self.doubled = netlist.labels, netlist.doubled
        self.supplies = {
            net
            for net, pins in self.nets.items()
            if len(pins) >= _A_LONG_NET or _A_SUPPLY.fullmatch(net)
        }
        self.told: set[str] = set()

    def leads_on(self, part: NetPart) -> bool:
        """Whether a reader goes through this part to its other end, as through a resistor."""
        return (
            len(part.pins) == 2
            and part.reference not in self.doubled
            and not (_AN_END.match(part.reference) or part.symbol.startswith("Connector"))
        )

    @staticmethod
    def _side(part: NetPart, pin: Pin) -> str:
        """Which end of a part this is, unless it doesn't matter."""
        name = _name(pin)
        if name and not _ONE_OF_TWO_ENDS.fullmatch(name):
            return name
        if part.symbol.partition(":")[2].startswith(("C_Polarized", "CP")):
            return "+" if pin.number == "1" else "-"
        polarized = _WITH_A_PLUS_SIDE.match(part.footprint.rpartition(":")[2])
        return "" if _EITHER_WAY_ROUND.match(part.reference) and not polarized else pin.number

    @staticmethod
    def titled(part: NetPart, side: str = "") -> str:
        words = f"{part.reference}{side and f'.{side}'} {part.value}".removesuffix("~").rstrip()
        return words if part.fitted else f"{words} (DNP)"

    @staticmethod
    def _pin(place: Place) -> str:
        reference, pin = place
        words = f"{reference}{pin.number and f'.{pin.number}'} {_name(pin)}".rstrip()
        return words + _DIRECTIONS.get(pin.kind, "")

    def _is_open(self, net: str) -> bool:
        return not net or (is_unnamed(net) and len(self.nets[net]) < 2)

    def _through(self, place: Place, seen: frozenset[str] = frozenset()) -> str:
        """A part with two pins, entered at one of them, and what it leads to."""
        reference, pin = place
        part = self.parts[reference]
        self.told.add(reference)
        far = next(other for other in part.pins if other != pin)
        words = self.titled(part, self._side(part, pin))
        others = [other for other in self.nets.get(far.net, ()) if other != (reference, far)]
        if far.net and not is_unnamed(far.net):
            return f"{words} > {self.labels[far.net]}"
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
        for pin in part.pins:
            words = f"{pin.number} {_name(pin)}".strip() or "?"
            if self._is_open(pin.net):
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
        title, note = f"{self.titled(part)}, {footprint}", self.notes.get(part.reference, "")
        return Block(title, note, tuple(lines), (part.reference,))

    def nets_with(self, name: str) -> list[str]:
        """The nets that are shown with this name, or that have it on their label."""
        return [
            net
            for net, label in self.labels.items()
            if name in {net, label} or net.endswith(f"/{name}")
        ]

    def net(self, net: str, *, supply_inputs: bool = True) -> str:
        """What is on a net. The supply pins of chips can be left out."""
        pins, small = [], []
        for place in sorted(self.nets[net], key=lambda place: number_order(place[0])):
            part = self.parts[place[0]]
            if self.leads_on(part):
                small.append(self._through(place))
            elif supply_inputs or place[1].kind != "power_in":
                pins.append(self._pin(place))
        return f"{self.labels[net]}: {_alike(pins + small) or 'only supply inputs'}"

    def blocks(self) -> Iterator[Block]:
        several = len({part.sheet for part in self.parts.values()}) > 1
        single = []
        ordered = sorted(
            (part for part in self.parts.values() if part.reference not in self.doubled),
            key=lambda part: (part.sheet, number_order(part.reference)),
        )
        sheet = None
        for part in ordered:
            if len(part.pins) == 1:
                single.append(part)
            elif part.pins and not self.leads_on(part):
                block = self.part(part)
                if several and part.sheet != sheet:
                    yield Block(f"Sheet {part.sheet}", "", ())
                sheet = part.sheet
                yield block
        if supplies := sorted(net for net in self.supplies if "GND" not in net):
            lines = tuple(self.net(net, supply_inputs=False) for net in supplies)
            names = tuple(self.labels[net] for net in supplies)
            yield Block("Supplies and other long nets", "", lines, names)
        if rest := [part for part in ordered if self._is_left(part)]:
            lines, names = tuple(map(self._between, rest)), tuple(part.reference for part in rest)
            yield Block("Parts between two other nets", "", lines, names)
        if single:
            words = (f"{self.titled(part)} = {self._where(part.pins[0])}" for part in single)
            names = tuple(part.reference for part in single)
            yield Block("Parts with one pin", "", (", ".join(words),), names)

    def _is_left(self, part: NetPart) -> bool:
        return self.leads_on(part) and part.reference not in self.told

    def _where(self, pin: Pin) -> str:
        return "open" if self._is_open(pin.net) else self.labels[pin.net]

    def _between(self, part: NetPart) -> str:
        ends = (f"{self._side(part, pin)} {self._where(pin)}".strip() for pin in part.pins)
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
        library, _colon, name = symbol.rpartition(":")
        known = symbol_fingerprints(library, name)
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
            footprints[footprint] = f"footprint from {library if name else 'no library'}"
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


def _counted(count: int, thing: str) -> str:
    return f"{count} {thing}{'s' * (count != 1)}"


def _remarks(
    netlist: Netlist, about_the_root: Iterable[Diagnostic], gone: Iterable[str]
) -> Iterator[str]:
    for remark in about_the_root:
        yield f"{remark.message[:1].upper()}{remark.message[1:]}."
    for sheet in gone:
        yield f"{sheet}."
    if doubled := _by_reference(name for name in netlist.doubled if netlist.parts[name].pins):
        yield (
            f"These references stand for several parts: {_some(doubled, _SHOWN)}. KiCad's netlist"
            " mixes them up, so those parts are left out, except where another part leads to them."
            " Annotate the schematic in KiCad first."
        )
    if netlist.lost:
        yield (
            f"KiCad's netlist doesn't mention {_counted(len(netlist.lost), 'pin')}, so what is open"
            f" here may be connected: {_some(netlist.lost, _SHOWN)}."
        )


def _facts(
    netlist: Netlist,
    notes: Mapping[str, str] | str,
    differences: list[str] | None,
    written: tuple[str, ...],
) -> Iterator[str]:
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
            "Compared with the board: it has every part, and its pads are connected like the pins"
            " in the schematic."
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
    """The circuit of a project, or only the parts and nets with these names."""
    root, about_the_root = root_to_check(root)
    tree = read_sheet_tree(root)
    if not tree.complete:
        raise ValueError(tree.problems[0].message)
    sheets = {sheet: read_utf8(sheet) for sheet in tree.sheets}
    netlist = read_netlist(root, tree, sheets)
    if doubled := [name for name in wanted if name in netlist.doubled]:
        count = netlist.doubled[doubled[0]]
        raise ValueError(f"{count} parts are called {doubled[0]}; annotate the schematic first")
    file = project_file_of(root).with_suffix(".kicad_pcb")
    board = read_utf8(file) if file.is_file() else ""
    differences = board_differences(netlist, board) if board else None
    try:
        used = with_every_use(tree, sheets)
        notes: Mapping[str, str] | str = _not_kicads(root, netlist, used, board)
    except ValueError as error:
        notes = str(error)
    known = {} if isinstance(notes, str) else notes
    written = _written(sheets.values())
    drawing = _Drawing(netlist, known)
    nets = {name: drawing.nets_with(name) for name in wanted if name not in netlist.parts}
    if unknown := [name for name, found in nets.items() if not found]:
        raise ValueError(f"{root.stem} has no part or net called {' or '.join(unknown)}")
    parts = len(netlist.parts) + sum(count - 1 for count in netlist.doubled.values())
    remarks = tuple(_remarks(netlist, about_the_root, tree.gone))
    facts = (f"{_counted(parts, 'part')} on {_counted(len(sheets), 'sheet')}.", *remarks)
    shown = None
    if wanted:
        facts = facts if remarks else ()
        parts_asked_for = _by_reference(name for name in wanted if name not in nets)
        blocks = tuple(drawing.part(netlist.parts[name]) for name in parts_asked_for)
        if nets:
            lines = tuple(map(drawing.net, dict.fromkeys(chain(*nets.values()))))
            blocks += (Block("Nets", "", lines, tuple(nets)),)
        places = chain(*(drawing.nets[net] for net in chain(*nets.values())))
        shown = frozenset(chain(parts_asked_for, (place[0] for place in places)))
    else:
        facts += tuple(_facts(netlist, notes, differences, written))
        blocks = tuple(drawing.blocks())
        if small := tuple(_small_parts(drawing)):
            blocks += (Block("Small parts that aren't exactly KiCad's own", "", small),)
    found = None if differences is None else tuple(differences)
    return CircuitReport(root, netlist, known, written, found, remarks, facts, blocks, shown)
