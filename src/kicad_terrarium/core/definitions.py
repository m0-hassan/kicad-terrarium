"""What symbols say about their pins and their footprint, in a schematic or in a library."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from kicad_terrarium.core.discover import cached_symbols
from kicad_terrarium.core.extract import SymbolDefinition, pluck_symbols
from kicad_terrarium.core.sexpr import Node, parse

_STACKED = re.compile(r"\[(.+)\]")
_RANGE = re.compile(r"(\D*)(\d+)-(\D*)(\d+)")
_LONGEST_RANGE = 1000


@dataclass(frozen=True)
class Definition:
    """A symbol as one sheet keeps it.

    ``pins`` has the name of each pin by its number, or several names joined by a slash.
    ``unconnected`` has the numbers of the pins that lead nowhere inside the part. ``mapped``
    says whether it has KiCad 11 pin maps, and ``footprint`` is what it brings along when
    somebody places it again.
    """

    pins: dict[str, str]
    unconnected: frozenset[str]
    mapped: bool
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
        mapped=any(item.mapped for item in definitions),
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


def _asked_for(symbol: Node) -> str | None:
    written = [item.text(1) or "" for item in symbol.all("property") if item.text() == "Footprint"]
    return written[-1] if written else None


def default_footprint(library: Mapping[str, SymbolDefinition], name: str) -> str | None:
    """What a library's symbol asks for. Where it says nothing itself, its parent decides."""
    parts, _missing = pluck_symbols(library, {name})
    asked = [_asked_for(parse(part.block, "symbol")) for part in parts.values()]
    return next((footprint for footprint in reversed(asked) if footprint), None)


def _definition(symbol: Node) -> Definition:
    """One copy. A pin can be drawn in several units, with another name or type in each."""
    names: dict[str, dict[str, None]] = {}
    types: dict[str, set[str | None]] = {}
    for pin in symbol.walk():
        if pin.head == "pin":
            name = pin.value_of("name") or ""
            for number in pin_numbers(pin.value_of("number") or ""):
                known = names.setdefault(number, {})
                if name not in {"", "~"}:
                    known[name] = None
                types.setdefault(number, set()).add(pin.text())
    return Definition(
        pins={number: "/".join(known) for number, known in names.items()},
        unconnected=frozenset(number for number, kinds in types.items() if kinds == {"no_connect"}),
        mapped=symbol.first("pin_maps") is not None,
        footprint=_asked_for(symbol),
    )


def read_definitions(sheet_text: str) -> dict[str, Definition]:
    """The symbols that a sheet keeps, by their name there. The last one of a name counts."""
    return {name: _definition(symbol) for name, symbol in cached_symbols(sheet_text)}
