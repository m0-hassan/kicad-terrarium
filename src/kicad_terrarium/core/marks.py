"""Which pins somebody has marked as not connected, with KiCad's little cross at their end."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping

from kicad_terrarium.core.definitions import pin_numbers, unit_and_style
from kicad_terrarium.core.discover import placed_number, placed_symbols, symbol_name
from kicad_terrarium.core.measures import numbers
from kicad_terrarium.core.sexpr import Node, parse

_STEPS = 10_000
_TURNED = {0: (1, 0, 0, -1), 90: (0, -1, -1, 0), 180: (-1, 0, 0, 1), 270: (0, 1, 1, 0)}
_STYLES = ("body_style", "convert")

Spot = tuple[int, int]


def _spot(form: Node | None) -> Spot:
    """A place in whole steps, the resolution that KiCad works with."""
    x, y = numbers(form, 2)
    return round(x * _STEPS), round(y * _STEPS)


def _ends(placement: Node, symbol: Node, unit: int) -> Iterator[tuple[str, Spot]]:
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
            yield pin.value_of("number") or "", (left + right, top + down)


def marked_pins(text: str, places: Collection[str] = ()) -> Mapping[str, Collection[str]]:
    """The numbers of the marked pins in a sheet, by the reference of their part.

    ``places`` are those where the project has this sheet, as for ``placed_symbols``.
    """
    sheet = parse(text, "kicad_sch", everything=True)
    crosses = {_spot(mark.first("at")) for mark in sheet.all("no_connect")}
    symbols = {
        symbol_name(symbol.text() or ""): symbol
        for kept in sheet.all("lib_symbols")
        for symbol in kept.all("symbol")
    }
    found: dict[str, set[str]] = defaultdict(set)
    placed = zip(placed_symbols(text, places), sheet.all("symbol"), strict=True)
    for item, placement in placed if crosses else ():
        symbol = symbols.get(item.definition)
        if symbol is not None:
            for number, end in _ends(placement, symbol, item.unit):
                if end in crosses:
                    found[item.reference] |= pin_numbers(number)
    return found
