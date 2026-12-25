"""Short fingerprints that tell whether a symbol or footprint is still the same part.

Only what makes it another part counts: the pins of a symbol, and the pads and holes of a
footprint. KiCad writes a whole library anew when somebody saves one symbol in it, so
texts, drawings, 3D models and the way a file is written make no difference.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from kicad_terrarium.core.definitions import pin_numbers, unit_and_style
from kicad_terrarium.core.discover import cached_symbols, is_hidden, placed_symbols
from kicad_terrarium.core.footprints import (
    board_footprints,
    read_board,
    read_footprint,
)
from kicad_terrarium.core.measures import numbers
from kicad_terrarium.core.placement import placed_angle
from kicad_terrarium.core.sexpr import Node, parse

FINGERPRINT_LENGTH = 3
_NEVER_CONNECTED = "no_connect"
_STEPS_IN_A_SYMBOL = 10_000
_STEPS_ON_A_BOARD = 100_000
_STEPS_IN_A_DEGREE = 1000
_CORNERS = ("xy", "start", "mid", "end", "center")

Trait = Sequence[object]


class Pin(NamedTuple):
    """What makes a pin the same one. ``supply`` says that it is a hidden supply pin."""

    unit: int
    style: int
    number: str
    name: str
    kind: str | None
    supply: bool
    x: int
    y: int

    def belongs_to(self, unit: int, style: int) -> bool:
        """Whether a placed unit has it. Zero stands for all units or styles."""
        return self.unit in (0, unit) and self.style in (0, style)


def _shortened(traits: Iterable[Trait]) -> str:
    """The first 18 bits of a digest, whatever order the traits come in."""
    text = "\n".join(sorted(json.dumps(trait) for trait in traits))
    return base64.b64encode(hashlib.sha256(text.encode()).digest())[:FINGERPRINT_LENGTH].decode()


def _place(node: Node | None, steps: int, side: int = 1) -> list[int]:
    """A point or a size in whole steps, the resolution that KiCad works with."""
    x, y = numbers(node, 2)
    return [round(x * steps), side * round(y * steps)]


def _label(pin: Node, head: str) -> str:
    written = pin.value_of(head) or ""
    return "" if written == "~" else written


def _pins(symbol: Node) -> Iterator[Pin]:
    """Each pin with its unit and body style. A hidden supply pin connects by its name."""
    for part in (symbol, *symbol.all("symbol")):
        unit, style = unit_and_style(part, symbol)
        for pin in part.all("pin"):
            x, y = _place(pin.first("at"), _STEPS_IN_A_SYMBOL)
            supply = pin.text() == "power_in" and is_hidden(pin)
            number, name = _label(pin, "number"), _label(pin, "name")
            yield Pin(unit, style, number, name, pin.text(), supply, x, y)


def symbol_fingerprint(blocks: Iterable[str]) -> str:
    """The pins of a symbol, given with all of its parents, from which it may have them."""
    return _shortened(
        pin for block in blocks for pin in _pins(parse(block, "symbol", everything=True))
    )


def connections(block: str, units: Iterable[tuple[int, int]]) -> list[str]:
    """How a symbol connects, as a text for each of these units with their body styles.

    It is equal for two symbols that do it in the same way. What type a pin has only matters to
    KiCad's rule check, except that one of the type ``no_connect`` never connects. That it is
    hidden matters for the supply pin of a part, which then connects by its name, but not in a
    power symbol. Those reach all sheets or only their own, and jumpers connect some pins with
    each other.
    """
    symbol = parse(block, "symbol", everything=True)
    power = symbol.first("power")
    pins = [
        (
            pin,
            [
                *pin[2:4],
                pin.kind == _NEVER_CONNECTED,
                pin.supply and power is None,
                *pin[6:],
            ],
        )
        for pin in _pins(symbol)
    ]
    jumpers = (
        sorted(word.text for word in group.words)
        for groups in symbol.all("jumper_pin_groups")
        for group in groups.children
    )
    others = [
        power is not None and (power.text() or "global"),
        symbol.value_of("duplicate_pin_numbers_are_jumpers") == "yes",
        sorted(jumpers),
    ]
    return [
        json.dumps([others, *sorted(trait for pin, trait in pins if pin.belongs_to(*unit))])
        for unit in units
    ]


def _placed_pins(symbols: Iterable[Node], unit: int, style: int) -> Iterator[tuple[str, Pin]]:
    """The pins of a placed unit, once for each pad that they are for."""
    for symbol in symbols:
        for pin in _pins(symbol):
            if pin.belongs_to(unit, style):
                yield from ((number, pin) for number in pin_numbers(pin.number))


def _contacts(symbols: Sequence[Node], unit: int, style: int) -> set[tuple[str, str, int, int]]:
    """How a placed unit connects: each pad with the place of its pin.

    A hidden supply pin connects by its name, wherever it is, so it has that instead of a place.
    A pin of the type ``no_connect`` never connects, even if a wire ends at it.
    """
    power = any(symbol.first("power") is not None for symbol in symbols)
    return {
        (number, pin.name, 0, 0) if pin.supply and not power else (number, "", pin.x, pin.y)
        for number, pin in _placed_pins(symbols, unit, style)
        if pin.kind != _NEVER_CONNECTED
    }


@dataclass(frozen=True)
class LostPins:
    """The pins of a sheet's symbol that lose their wire when it is updated from the library.

    KiCad leaves the wires where they are, so a pin has to stay at its place. The ``moved`` ones
    are elsewhere in the library's version. Each comes with the other pins of the design that were
    at its new place, because it gets their wire. The ``closed`` ones are there, but KiCad connects
    nothing to them any more, and the ``gone`` ones aren't in the library's version of that unit.
    """

    moved: dict[str, set[str]] = field(default_factory=dict)
    closed: set[str] = field(default_factory=set)
    gone: set[str] = field(default_factory=set)

    @property
    def numbers(self) -> set[str]:
        return self.moved.keys() | self.closed | self.gone

    def __bool__(self) -> bool:
        return bool(self.numbers)

    def add(self, other: LostPins) -> None:
        """Take in the pins of another copy. Each is only in one of the three."""
        for pin, others in other.moved.items():
            self.moved.setdefault(pin, set()).update(others)
        self.closed.update(other.closed)
        self.gone.update(other.gone)
        self.closed.difference_update(self.moved)
        self.gone.difference_update(self.moved, self.closed)


def disconnected(copy: str, library: Iterable[str], placed: Iterable[tuple[int, int]]) -> LostPins:
    """What an update from the library would do to the wires of a sheet's symbol.

    ``library`` is the symbol there with all of its parents, and ``placed`` has the units that
    parts use, each with its body style.
    """
    before = [parse(copy, "symbol", everything=True)]
    after = [parse(block, "symbol", everything=True) for block in library]
    lost = LostPins()
    for unit, style in placed:
        old, new = _contacts(before, unit, style), _contacts(after, unit, style)
        there = {number for number, _pin in _placed_pins(after, unit, style)}
        found = LostPins()
        for number in {contact[0] for contact in old - new}:
            places = {contact[1:] for contact in new if contact[0] == number}
            if places:
                others = {contact[0] for contact in old if contact[1:] in places}
                found.moved[number] = others - {number}
            else:
                (found.closed if number in there else found.gone).add(number)
        lost.add(found)
    return lost


def _layers(pad: Node, side: int) -> list[str]:
    """The layers of a pad, with front and back exchanged for one from the other side."""
    names = {word.text for node in pad.all("layers") for word in node.words}
    if side < 0:
        other = {"F.": "B.", "B.": "F."}
        names = {other.get(name[:2], name[:2]) + name[2:] for name in names}
    return sorted(names)


def _pads(footprint: Node, turned: float = 0.0, side: int = 1) -> Iterator[Trait]:
    """Each pad and hole as the library has it, however the footprint lies on a board."""
    for pad in footprint.all("pad"):
        at, drill = pad.first("at"), pad.first("drill")
        width, height = _place(drill, _STEPS_ON_A_BOARD)
        angle = side * (numbers(at, 3)[2] - turned)
        yield [
            *(pad.text(index) for index in range(3)),
            *_place(at, _STEPS_ON_A_BOARD, side),
            round(angle * _STEPS_IN_A_DEGREE) % (360 * _STEPS_IN_A_DEGREE),
            *_place(pad.first("size"), _STEPS_ON_A_BOARD),
            *(width, height or width),
            *_place(drill.first("offset") if drill is not None else None, _STEPS_ON_A_BOARD, side),
            _layers(pad, side),
            sorted(
                _place(corner, _STEPS_ON_A_BOARD, side)
                for shapes in pad.all("primitives")
                for corner in shapes.walk()
                if corner.head in _CORNERS
            ),
        ]


def footprint_fingerprint(text: str) -> str:
    """The pads and holes of a footprint file."""
    return _shortened(_pads(read_footprint(text, everything=True)))


def copied_symbol(text: str, name: str) -> str | None:
    """The pins of one of the symbols that a sheet keeps, under the name that it has there."""
    symbol = dict(cached_symbols(text)).get(name)
    return symbol_fingerprint([text[symbol.start : symbol.end]]) if symbol is not None else None


def fingerprints_in_sheet(text: str, part: str) -> set[str]:
    """The pins that a sheet's own copies of a library symbol have."""
    used = {item.definition for item in placed_symbols(text) if str(item.symbol_id) == part}
    return {
        symbol_fingerprint([text[symbol.start : symbol.end]])
        for name, symbol in cached_symbols(text)
        if name in used
    }


def placed_fingerprint(text: str) -> str:
    """The pads and holes of a footprint on a board, turned back to the front."""
    footprint = parse(text, everything=True)
    side = -1 if footprint.value_of("layer") == "B.Cu" else 1
    return _shortened(_pads(footprint, placed_angle(footprint), side))


def fingerprints_on_board(text: str, part: str) -> set[str]:
    """The pads and holes that a board's own copies of a library footprint have."""
    copies = (item for item in board_footprints(read_board(text)) if item.text() == part)
    return {placed_fingerprint(text[copy.start : copy.end]) for copy in copies}
