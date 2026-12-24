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
    """

    sheet: Path
    item: PlacedSymbol
    definition: Definition | None
    copies: frozenset[tuple[Path, str]] = frozenset()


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
            yield Part(sheet, item, known.get(item.definition), copy)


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
        known = [unit.definition for unit in part if unit.definition is not None]
        first = next((unit for unit in part if unit.definition is None), part[0])
        definition = joined(known) if first.definition is not None else None
        remapped = any(unit.item.remapped for unit in part)
        copies = frozenset(copy for unit in part for copy in unit.copies)
        footprints = dict.fromkeys(unit.item.footprint for unit in part if unit.item.footprint)
        for footprint in footprints or [""]:
            item = replace(first.item, footprint=footprint, remapped=remapped)
            found.append(Part(first.sheet, item, definition, copies))
    return found
