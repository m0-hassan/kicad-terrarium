"""Short fingerprints that tell whether a symbol or footprint is still the same part.

Only what makes it another part counts: the pins of a symbol, and the pads and holes of a
footprint. KiCad writes a whole library anew when somebody saves one symbol in it, so
texts, drawings, 3D models and the way a file is written make no difference.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from collections.abc import Iterable, Iterator

from kicad_terrarium.core.discover import cached_symbols, placed_symbols
from kicad_terrarium.core.footprints import board_footprints, read_board, read_footprint
from kicad_terrarium.core.sexpr import Node, SExprError, parse

FINGERPRINT_LENGTH = 3
_STEPS_IN_A_SYMBOL = 10_000
_STEPS_ON_A_BOARD = 100_000
_STEPS_IN_A_DEGREE = 1000
_UNIT_AND_STYLE = re.compile(r"_(\d+)_(\d+)$")
_CORNERS = ("xy", "start", "mid", "end", "center")

Trait = list[object]


def _shortened(traits: Iterable[Trait]) -> str:
    """The first 18 bits of a digest, whatever order the traits come in."""
    text = "\n".join(sorted(json.dumps(trait) for trait in traits))
    return base64.b64encode(hashlib.sha256(text.encode()).digest())[:FINGERPRINT_LENGTH].decode()


def _numbers(node: Node | None, count: int) -> list[float]:
    """The first numbers in a form, with zeros for the ones that aren't there."""
    words = node.words if node is not None else []
    try:
        values = [float(word.text) for word in words if word.text != "oval"][:count]
    except ValueError:
        values = [math.nan]
    if node is not None and not all(map(math.isfinite, values)):
        raise SExprError(f"({node.head} ...) has something other than numbers")
    return values + [0.0] * (count - len(values))


def _place(node: Node | None, steps: int, side: int = 1) -> list[int]:
    """A point or a size in whole steps, the resolution that KiCad works with."""
    x, y = _numbers(node, 2)
    return [round(x * steps), side * round(y * steps)]


def _is_hidden(pin: Node) -> bool:
    hide = pin.first("hide")
    return hide.text() != "no" if hide is not None else "hide" in {w.text for w in pin.words[2:]}


def _label(pin: Node, head: str) -> str:
    written = pin.value_of(head) or ""
    return "" if written == "~" else written


def _pins(symbol: Node) -> Iterator[Trait]:
    """Each pin with its unit and body style. A hidden supply pin connects by its name."""
    for unit in (symbol, *symbol.all("symbol")):
        place = _UNIT_AND_STYLE.search(unit.text() or "") if unit is not symbol else None
        for pin in unit.all("pin"):
            yield [
                *(map(int, place.groups()) if place else (1, 1)),
                _label(pin, "number"),
                _label(pin, "name"),
                pin.text(),
                pin.text() == "power_in" and _is_hidden(pin),
                *_place(pin.first("at"), _STEPS_IN_A_SYMBOL),
            ]


def symbol_fingerprint(blocks: Iterable[str]) -> str:
    """The pins of a symbol, given with all of its parents, from which it may have them."""
    return _shortened(
        pin for block in blocks for pin in _pins(parse(block, "symbol", everything=True))
    )


def connections(block: str) -> str:
    """How a symbol connects, as text that is equal for two that do it in the same way.

    What type a pin has only matters to KiCad's rule check. That it is hidden matters for the
    supply pin of a part, which then connects by its name, but not in a power symbol. Those
    reach all sheets or only their own, and jumpers connect some pins with each other.
    """
    symbol = parse(block, "symbol", everything=True)
    power = symbol.first("power")
    pins = ([*pin[:4], bool(pin[5]) and power is None, *pin[6:]] for pin in _pins(symbol))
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
    return "\n".join([json.dumps(others), *sorted(map(json.dumps, pins))])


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
        angle = side * (_numbers(at, 3)[2] - turned)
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


def fingerprints_in_sheet(text: str, part: str) -> set[str]:
    """The pins that a sheet's own copies of a library symbol have."""
    used = {item.definition for item in placed_symbols(text) if str(item.symbol_id) == part}
    return {
        symbol_fingerprint([text[symbol.start : symbol.end]])
        for name, symbol in cached_symbols(text)
        if name in used
    }


def fingerprints_on_board(text: str, part: str) -> set[str]:
    """The pads that a board's own copies of a library footprint have, turned back to the front."""
    found: set[str] = set()
    for footprint in board_footprints(read_board(text)):
        if footprint.text() == part:
            whole = parse(text[footprint.start : footprint.end], everything=True)
            turned = _numbers(whole.first("at"), 3)[2]
            side = -1 if whole.value_of("layer") == "B.Cu" else 1
            found.add(_shortened(_pads(whole, turned, side)))
    return found
