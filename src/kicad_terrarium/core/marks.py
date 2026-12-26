"""What is at the end of each pin in a sheet: a cross, a wire, a label, another pin, or nothing."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from kicad_terrarium.core.definitions import pin_numbers, unit_and_style
from kicad_terrarium.core.discover import is_hidden, placed_number, placed_symbols, symbol_name
from kicad_terrarium.core.measures import numbers
from kicad_terrarium.core.sexpr import Node, parse

_STEPS = 10_000
_TURNED = {0: (1, 0, 0, -1), 90: (0, -1, -1, 0), 180: (-1, 0, 0, 1), 270: (0, 1, 1, 0)}
_STYLES = ("body_style", "convert")
_MEETING = ("junction", "label", "global_label", "hierarchical_label")

Spot = tuple[int, int]


@dataclass
class PinEnds:
    """The numbers of the pins that one part has in one sheet.

    ``joined`` are those that something is attached to. ``crossed`` are those that somebody
    marked as not connected, unless something is attached there all the same. ``stacked`` has the
    pins that end on the same spot, which connects them.
    """

    drawn: set[str] = field(default_factory=set)
    crossed: set[str] = field(default_factory=set)
    joined: set[str] = field(default_factory=set)
    stacked: dict[str, set[str]] = field(default_factory=dict)


def _spot(form: Node | None) -> Spot:
    """A place in whole steps, the resolution that KiCad works with."""
    x, y = numbers(form, 2)
    return round(x * _STEPS), round(y * _STEPS)


def _ends(placement: Node, symbol: Node, unit: int) -> Iterator[tuple[Node, Spot]]:
    """Where the pins of a placed symbol end on the sheet, whose y axis points down."""
    left, top = _spot(placement.first("at"))
    angle, mirror = round(numbers(placement.first("at"), 3)[2]) % 360, placement.value_of("mirror")
    across, over, along, up = _TURNED.get(angle, _TURNED[0])
    style = placed_number(placement, *_STYLES)
    for part in (symbol, *symbol.all("symbol")):
        its_unit, its_style = unit_and_style(part, symbol)
        if its_unit not in (0, unit) or its_style not in (0, style):
            continue
        for pin in part.all("pin"):
            x, y = _spot(pin.first("at"))
            right, down = across * x + over * y, along * x + up * y
            right = -right if mirror == "y" else right
            down = -down if mirror == "x" else down
            yield pin, (left + right, top + down)


def _attached(sheet: Node) -> set[Spot]:
    """Where a pin can meet something: a wire's end, a junction, a label, a pin of a child sheet."""
    lines = [
        _spot(point)
        for line in sheet.all("wire", "bus")
        for points in line.all("pts")
        for point in points.all("xy")
    ]
    pins = [pin for child in sheet.all("sheet") for pin in child.all("pin")]
    spots = {*lines, *(_spot(item.first("at")) for item in (*sheet.all(*_MEETING), *pins))}
    for entry in sheet.all("bus_entry"):
        (left, top), (wide, high) = _spot(entry.first("at")), _spot(entry.first("size"))
        spots |= {(left, top), (left + wide, top + high)}
    return spots


def _is_joined_by_name(pin: Node) -> bool:
    """Whether KiCad joins a pin with the net of its name, because it is a hidden supply pin."""
    return pin.text() == "power_in" and is_hidden(pin)


def pin_ends(text: str, places: Collection[str] = ()) -> Mapping[str, PinEnds]:
    """What is at the pins of each part in a sheet, by the reference of the part.

    ``places`` are those where the project has this sheet, as for ``placed_symbols``.
    """
    sheet = parse(text, "kicad_sch", everything=True)
    crosses = {_spot(mark.first("at")) for mark in sheet.all("no_connect")}
    symbols = {
        symbol_name(symbol.text() or ""): symbol
        for kept in sheet.all("lib_symbols")
        for symbol in kept.all("symbol")
    }
    placed: list[tuple[str, list[tuple[Node, Spot]]]] = []
    for item, placement in zip(placed_symbols(text, places), sheet.all("symbol"), strict=True):
        symbol = symbols.get(item.definition)
        if symbol is not None:
            placed.append((item.reference, list(_ends(placement, symbol, item.unit))))
    meeting = Counter(end for _part, pins in placed for end in {end for _pin, end in pins})
    attached = _attached(sheet).union(end for end, parts in meeting.items() if parts > 1)
    found: dict[str, PinEnds] = defaultdict(PinEnds)
    for reference, pins in placed:
        same_spot = defaultdict[Spot, set[str]](set)
        for pin, end in pins:
            of_part = found[reference]
            named = pin_numbers(pin.value_of("number") or "")
            if pin.first("at"):
                same_spot[end] |= named
            of_part.drawn |= named
            if end in attached or _is_joined_by_name(pin):
                of_part.joined |= named
            elif end in crosses:
                of_part.crossed |= named
        for together in same_spot.values():
            for number in together if len(together) > 1 else ():
                found[reference].stacked.setdefault(number, set()).update(together)
    return found


def _wires(sheet: Node) -> dict[Spot, Spot]:
    """The ends of all wires, each with one end that stands for everything they lead to."""
    leads: dict[Spot, Spot] = {}

    def last(spot: Spot) -> Spot:
        while leads.setdefault(spot, spot) != spot:
            spot = leads[spot]
        return spot

    for wire in sheet.all("wire"):
        ends = [_spot(point) for points in wire.all("pts") for point in points.all("xy")]
        for end in ends[1:]:
            leads[last(end)] = last(ends[0])
    return {spot: last(spot) for spot in [*leads]}


def pins_along_a_wire(
    text: str, symbol: str, library: Iterable[str], places: Collection[str] = ()
) -> Mapping[str, set[str]]:
    """The pins that stay connected although an update of a symbol moves them.

    They end at another place on the same wire then. ``library`` has the symbol as it is there,
    with all of its parents. The result is by the reference of the part.
    """
    sheet = parse(text, "kicad_sch", everything=True)
    wires = _wires(sheet)
    kept = {
        symbol_name(copy.text() or ""): copy
        for copies in sheet.all("lib_symbols")
        for copy in copies.all("symbol")
    }
    newer = [parse(block, "symbol", everything=True) for block in library]
    found: dict[str, set[str]] = defaultdict(set)
    for item, placement in zip(placed_symbols(text, places), sheet.all("symbol"), strict=True):
        if str(item.symbol_id) != symbol or item.definition not in kept:
            continue
        before, after = (
            {
                number: end
                for version in versions
                for pin, end in _ends(placement, version, item.unit)
                for number in pin_numbers(pin.value_of("number") or "")
            }
            for versions in ([kept[item.definition]], newer)
        )
        found[item.reference] |= {
            number
            for number in before.keys() & after.keys()
            if before[number] in wires and wires[before[number]] == wires.get(after[number])
        }
    return found
