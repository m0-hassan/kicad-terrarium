"""The parts of a board, each with the pins of all its units."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from kicad_terrarium.core.definitions import Definition, joined
from kicad_terrarium.core.discover import placed_symbols
from kicad_terrarium.core.models import PlacedSymbol


@dataclass(frozen=True)
class Part:
    """A placed symbol with the copy of its definition that its sheet keeps, if there is one.

    ``copies`` says for each unit in which sheet that copy is, and what it is called there.
    ``drawn`` has the pins that are in a sheet. Those of a unit that nobody placed, such as the
    second pole of a switch, are missing there.
    """

    sheet: Path
    item: PlacedSymbol
    definition: Definition | None
    copies: frozenset[tuple[Path, str]] = frozenset()
    drawn: frozenset[str] = frozenset()


def is_soldered(item: PlacedSymbol) -> bool:
    """Whether a symbol stands for a part on the board. Those for power and ground never do."""
    return item.on_board and not item.dnp and not item.reference.startswith("#")


def soldered_units(
    sheet: Path, text: str, known: Mapping[str, Definition], places: Collection[str] = ()
) -> Iterator[Part]:
    """What one sheet puts on the board. A part with several units comes once for each."""
    for item in placed_symbols(text, places):
        if is_soldered(item):
            copy = frozenset({(sheet, item.definition)})
            definition = known.get(item.definition)
            pins = definition.units.items() if definition is not None else ()
            drawn = frozenset(number for number, units in pins if units & {0, item.unit})
            yield Part(sheet, item, definition, copy, drawn)


def _own_pins(definition: Definition, unit: int, placed: set[int]) -> Definition:
    """A unit's copy of the symbol without the pins of the other units that are placed.

    Each of those has a copy of its own, which may be another version of the symbol.
    """
    others = placed - {unit}
    pins = {
        number: name
        for number, name in definition.pins.items()
        if definition.units[number] - others
    }
    return replace(definition, pins=pins)


def whole_parts(units: Iterable[Part]) -> list[Part]:
    """One entry for each part, with the pins of all its units.

    KiCad takes the footprint from any unit that has one. Different footprints stay apart. Parts
    without a number can't be told from each other, so those that are alike are one entry.
    """
    parts: dict[object, list[Part]] = {}
    for unit in units:
        item = unit.item
        numbered = item.reference[-1:].isdecimal()
        same = (item.symbol_id,) if numbered else (item.definition, item.footprint)
        parts.setdefault((item.reference, *same), []).append(unit)
    found: list[Part] = []
    for part in parts.values():
        placed = {unit.item.unit for unit in part}
        known = [
            _own_pins(unit.definition, unit.item.unit, placed)
            for unit in part
            if unit.definition is not None
        ]
        first = next((unit for unit in part if unit.definition is None), part[0])
        definition = joined(known) if first.definition is not None else None
        remapped = any(unit.item.remapped for unit in part)
        copies = frozenset(copy for unit in part for copy in unit.copies)
        drawn = frozenset(number for unit in part for number in unit.drawn)
        footprints = dict.fromkeys(unit.item.footprint for unit in part if unit.item.footprint)
        for footprint in footprints or [""]:
            item = replace(first.item, footprint=footprint, remapped=remapped)
            found.append(Part(first.sheet, item, definition, copies, drawn))
    return found
