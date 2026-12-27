"""What symbols say about their pins and their footprint, in a schematic or in a library."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from kicad_terrarium.core.discover import cached_symbols
from kicad_terrarium.core.extract import SymbolDefinition, pluck_symbols
from kicad_terrarium.core.sexpr import (
    Node,
    Replacement,
    Word,
    apply_replacements,
    parse,
    quote,
)

_STACKED = re.compile(r"\[(.+)\]")
_RANGE = re.compile(r"(\D*)(\d+)-(\D*)(\d+)")
_LONGEST_RANGE = 1000
_UNIT_AND_STYLE = re.compile(r"_(\d+)_(\d+)$")


@dataclass(frozen=True)
class Definition:
    """A symbol as one sheet keeps it.

    ``pins`` has the name of each pin by its number, or several names joined by a slash.
    ``unconnected`` has the numbers of the pins that lead nowhere inside the part, and ``units``
    says where each pin is drawn. ``functions`` has what else some pins can do, which KiCad's
    symbols for processors say. ``mapped`` says whether it has KiCad 11 pin maps, ``is_power``
    whether it only names a supply or ground, and ``footprint`` is what it brings along when
    somebody places it again.
    """

    pins: dict[str, str]
    unconnected: frozenset[str]
    units: dict[str, frozenset[int]]
    functions: dict[str, tuple[str, ...]]
    mapped: bool
    is_power: bool
    footprint: str | None


def joined(definitions: Sequence[Definition]) -> Definition:
    """All units of a part as one symbol. A unit that somebody edited has a copy of its own."""
    pins = {number: name for item in definitions for number, name in item.pins.items()}
    return Definition(
        pins=pins,
        unconnected=frozenset(
            number
            for number in pins
            if all(number in item.unconnected for item in definitions if number in item.pins)
        ),
        units={
            number: frozenset(unit for item in definitions for unit in item.units.get(number, ()))
            for number in pins
        },
        functions={number: of for item in definitions for number, of in item.functions.items()},
        mapped=any(item.mapped for item in definitions),
        is_power=any(item.is_power for item in definitions),
        footprint=next((item.footprint for item in definitions if item.footprint), None),
    )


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


def footprint_field(symbol: Node) -> Word | None:
    """Where a symbol names the footprint it asks for. The last field of several counts."""
    fields = (item.word(1) for item in symbol.all("property") if item.text() == "Footprint")
    return next(reversed([word for word in fields if word is not None]), None)


def _asked_for(symbol: Node) -> str | None:
    field = footprint_field(symbol)
    return field.text if field is not None else None


def _new_field(symbol: Node, footprint: str) -> Replacement:
    """The field for a footprint, behind the last of the others."""
    *_others, end = [symbol.words[0].end, *(field.end for field in symbol.all("property"))]
    hidden = "(at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes))"
    return end, end, f' (property "Footprint" {quote(footprint)} {hidden})'


def own_footprint(definition: SymbolDefinition) -> str:
    """The footprint that a symbol names itself, or nothing."""
    return _asked_for(parse(definition.block, "symbol")) or ""


def asking_for(definition: SymbolDefinition, footprint: str) -> SymbolDefinition:
    """The same symbol with another footprint. Not a character changes besides that name.

    A symbol without the field gets one, hidden as KiCad has it.
    """
    symbol = parse(definition.block, "symbol")
    field = footprint_field(symbol)
    if (field.text if field is not None else "") == footprint:
        return definition
    change = field.replaced_by(footprint) if field is not None else _new_field(symbol, footprint)
    return replace(definition, block=apply_replacements(definition.block, [change]))


def stands_alone(definition: SymbolDefinition) -> bool:
    """Whether a symbol is a part that no other symbol can name a footprint for.

    Symbols for power and ground are no parts, and a derived one takes what its parent names.
    """
    symbol = parse(definition.block, "symbol")
    return symbol.first("power") is None and symbol.first("extends") is None


def footprint_name(footprint: str) -> str:
    """A footprint's own name, without its library."""
    return footprint.rpartition(":")[2]


def same_part(first: SymbolDefinition, second: SymbolDefinition) -> bool:
    """Whether two symbols are the same, apart from the library that their footprint is in."""
    asked, other = own_footprint(first), own_footprint(second)
    return footprint_name(asked) == footprint_name(other) and first.same_as(
        asking_for(second, asked)
    )


def default_footprint(library: Mapping[str, SymbolDefinition], name: str) -> str | None:
    """What a library's symbol asks for. Where it says nothing itself, its parent decides."""
    parts, _missing = pluck_symbols(library, {name})
    asked = [_asked_for(parse(part.block, "symbol")) for part in parts.values()]
    return next((name for name in reversed(asked) if name not in {None, "", "~"}), None)


def unit_and_style(part: Node, symbol: Node) -> tuple[int, int]:
    """Which unit and body style a part of a symbol is for. Zero means all of them."""
    place = _UNIT_AND_STYLE.search(part.text() or "") if part is not symbol else None
    return (int(place[1]), int(place[2])) if place else (1, 1)


def _definition(symbol: Node) -> Definition:
    """One copy. A pin can be drawn in several units, with another name or type in each."""
    names: dict[str, dict[str, None]] = {}
    types: dict[str, set[str | None]] = {}
    units: dict[str, set[int]] = {}
    functions: dict[str, tuple[str, ...]] = {}
    for part in (symbol, *symbol.all("symbol")):
        unit, _style = unit_and_style(part, symbol)
        for pin in part.all("pin"):
            name = pin.value_of("name") or ""
            for number in pin_numbers(pin.value_of("number") or ""):
                known = names.setdefault(number, {})
                if name not in {"", "~"}:
                    known[name] = None
                types.setdefault(number, set()).add(pin.text())
                units.setdefault(number, set()).add(unit)
                if others := [other.text() or "" for other in pin.all("alternate")]:
                    functions[number] = tuple(others)
    return Definition(
        pins={number: "/".join(known) for number, known in names.items()},
        unconnected=frozenset(number for number, kinds in types.items() if kinds == {"no_connect"}),
        units={number: frozenset(drawn) for number, drawn in units.items()},
        functions=functions,
        mapped=symbol.first("pin_maps") is not None,
        is_power=symbol.first("power") is not None,
        footprint=_asked_for(symbol),
    )


def pins_of(blocks: Iterable[str]) -> dict[str, str]:
    """The name of each pin of a symbol, by its number. The blocks are it and its parents."""
    pins: dict[str, str] = {}
    for block in blocks:
        pins |= _definition(parse(block, "symbol")).pins
    return pins


def read_definitions(sheet_text: str) -> dict[str, Definition]:
    """The symbols that a sheet keeps, by their name there. The last one of a name counts."""
    return {name: _definition(symbol) for name, symbol in cached_symbols(sheet_text)}
