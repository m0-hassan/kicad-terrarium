"""What KiCad's own library says about the pins of a part that a design draws itself.

KiCad ships a symbol for thousands of parts to buy, and people have compared them with their
datasheets. A design with the same part and other pins has a mistake, or KiCad has one. The
list comes from KiCad's official repository and is part of kt, see
``tools/list_stock_libraries.py``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from functools import cached_property, lru_cache
from typing import Any, NamedTuple

from kicad_terrarium.core.models import FootprintId
from kicad_terrarium.core.pin_names import (
    NamedPin,
    compare_pins,
    is_blank,
    is_ground,
    is_rail,
    is_unconnected,
    same_name,
)
from kicad_terrarium.core.stock import read_list

KNOWN_PARTS = "pins-of-parts.json.gz"
FEWEST_PINS = 3
_MOST_PINS_OF_A_TRANSISTOR = 5
_SHORTEST_NAME, _SHORTEST_START, _LONGEST_ENDING = 4, 5, 7
_NOT_IN_A_NAME = re.compile(r"[\s_-]")
_MAKER_BEFORE_74 = re.compile(r"[A-Z]{1,4}(?=74[A-Z]{1,4}\d)")
_TWO_ROWS_OF_LEADS = re.compile(r"[a-z]*(DIP|SO|SOIC|SOJ|SOP)(?![a-z])", re.IGNORECASE)
_SHAPES = {
    "leads on two sides": re.compile(r"DIP|SOP|SOIC|SOJ|(?<![A-Z])SO(?![A-Z])", re.IGNORECASE),
    "contacts on two sides": re.compile(r"DFN|SON(?![A-Z])", re.IGNORECASE),
    "contacts on four sides": re.compile(r"QFN|QFP|LCC|LFCSP", re.IGNORECASE),
    "balls": re.compile(r"BGA|WLCSP|DSBGA", re.IGNORECASE),
}
_LEADS_AT_ITS_ENDS = re.compile(r"TSOP(?!.?II)", re.IGNORECASE)
_THROUGH_HOLE = re.compile(r"DIP|SIP|TO.?\d", re.IGNORECASE)
_ONE_OF_SEVERAL_LINES = re.compile(r"(I/?O|CH|LINE)_?\d*", re.IGNORECASE)
_MOST_PINS_OF_A_PROTECTION = 10
_CHANNEL = re.compile(r"\d+|[A-D]")
_NUMBERS_OF_ITS_OWN = re.compile(
    r"(LED|Display|RF_Module|MCU_Module|Transistor|Diode|Converter|Sensor|Audio_Module)"
)
_FEWEST_FOR_AN_ORDER, _NEARLY_ALL = 10, 0.8
_A_MODULE = re.compile(r"breakout|module|board|shield|socket|adapter|adafruit", re.IGNORECASE)


@dataclass(frozen=True)
class KnownPart:
    """A part as KiCad has it. ``packages`` are its filters for footprints that fit."""

    name: str
    pins: Mapping[str, str]
    packages: tuple[str, ...]

    def is_meant_for(self, footprint: FootprintId) -> bool:
        return any(_covers(package, footprint) for package in self.packages)

    def comes_in(self, footprint: FootprintId) -> bool:
        """Whether KiCad has these pins for this package.

        A chip has the same pins in every package with as many leads on two sides. A transistor
        or a small regulator doesn't.
        """
        if self.is_meant_for(footprint):
            return True
        if len(self.pins) <= _MOST_PINS_OF_A_TRANSISTOR:
            return False
        return not self.packages or (
            _TWO_ROWS_OF_LEADS.match(footprint.name) is not None
            and any(map(_TWO_ROWS_OF_LEADS.match, self.packages))
        )


class KicadsPins(NamedTuple):
    """The pins of KiCad's symbol that lead somewhere, and the last number that it has."""

    connected: frozenset[str]
    last: int


def _covers(package: str, footprint: FootprintId) -> bool:
    """Whether one of a symbol's filters means a footprint. Few of them name its library."""
    name = str(footprint) if ":" in package else footprint.name
    return fnmatchcase(name.casefold(), package.casefold())


def _plain(name: str) -> str:
    """A part's name without what people write differently."""
    return _MAKER_BEFORE_74.sub("", _NOT_IN_A_NAME.sub("", name).upper(), count=1)


def is_part_number(name: str) -> bool:
    """Whether a name can be that of a part to buy, unlike 10k or LED."""
    plain = _plain(name)
    return (
        len(plain) >= _SHORTEST_NAME
        and re.search(r"\d", plain) is not None
        and re.search(r"[A-Z]", plain) is not None
    )


class _KnownParts:
    def __init__(self, content: dict[str, Any]) -> None:
        self._pins: list[str] = content["pins"]
        self._packages: list[str] = content["packages"]
        self._parts: dict[str, list[int]] = content["parts"]
        self._names: dict[str, list[str]] = {}
        for part in self._parts:
            self._names.setdefault(_plain(part.partition(":")[2]), []).append(part)

    @cached_property
    def _open_names(self) -> dict[str, list[tuple[str, str]]]:
        """The names in which an ``x`` stands for any character, by how they begin."""
        found: dict[str, list[tuple[str, str]]] = {}
        for part in self._parts:
            name = part.partition(":")[2]
            if "x" in name:
                pattern = _NOT_IN_A_NAME.sub("", name).replace("x", "?").upper()
                found.setdefault(pattern[:_SHORTEST_NAME], []).append((pattern, part))
        return found

    def _called(self, name: str) -> list[str]:
        """KiCad's symbols for a part. The end of an order number names its package or its reel."""
        plain = _plain(name)
        if plain in self._names:
            return self._names[plain]
        patterns = self._open_names.get(plain[:_SHORTEST_NAME], ())
        if found := [part for pattern, part in patterns if fnmatchcase(plain, pattern)]:
            return found
        for end in range(len(plain) - 1, len(plain) - _LONGEST_ENDING - 1, -1):
            start = plain[:end]
            if end < _SHORTEST_START or not re.search(r"\d\d", start):
                break
            if start in self._names and not (start[-1:].isdigit() and plain[end].isdigit()):
                return self._names[start]
        return []

    def find(self, name: str) -> Iterator[KnownPart]:
        for part in self._called(name) if is_part_number(name) else ():
            pins, packages = self._parts[part]
            table = dict(line.split(" ", 1) for line in self._pins[pins].split("\n"))
            yield KnownPart(part, table, tuple(self._packages[packages].split()))


@lru_cache(maxsize=1)
def _known_parts() -> _KnownParts:
    empty: dict[str, Any] = {"pins": [], "packages": [], "parts": {}}
    return _KnownParts(read_list(KNOWN_PARTS) or empty)


def _counts_from_another_number(swapped: Iterable[NamedPin]) -> bool:
    """Whether somebody only began to count elsewhere, with A1 to A8 instead of A0 to A7."""
    steps = set()
    for _number, name, right in swapped:
        own, other = re.findall(r"\d+", name), re.findall(r"\d+", right)
        if not own or not other:
            return False
        steps.add(int(own[-1]) - int(other[-1]))
    return len(steps) == 1 and steps <= {-1, 1}


def _only_other_lines(part: KnownPart, swapped: Iterable[NamedPin]) -> bool:
    """Whether a chip that protects several lines has them in another order.

    Its lines are all alike, and any of them can protect any signal.
    """
    return len(part.pins) <= _MOST_PINS_OF_A_PROTECTION and all(
        _ONE_OF_SEVERAL_LINES.fullmatch(name.replace("{slash}", "/"))
        for _number, own, right in swapped
        for name in (own, right)
    )


def _odd_word(own: str, other: str) -> tuple[str, str, str] | None:
    """The only letter or number that two names differ in: the name without it, and both."""
    one, two = (re.findall(r"\d+|\D", name.upper()) for name in (own, other))
    odd = [place for place, (a, b) in enumerate(zip(one, two, strict=False)) if a != b]
    if len(one) != len(two) or len(odd) != 1:
        return None
    [place] = odd
    return "".join([*one[:place], "?", *one[place + 1 :]]), one[place], two[place]


def _only_other_channels(pins: Mapping[str, str], swapped: tuple[NamedPin, ...]) -> bool:
    """Whether whole channels are exchanged, such as two gates of a 7400. They are all alike.

    A channel has several pins, and each of them has to be exchanged. Pins such as CFG1 and CFG2
    also differ only in a number, but there is just one of each, and they do different things. So do
    RX and TX, and the two sides of a chip that has a supply for each.
    """
    channels: dict[str, str] = {}
    kinds = set()
    for _number, own, right in swapped:
        found = _odd_word(own, right)
        if found is None or not _CHANNEL.fullmatch(found[1]) or is_rail(own):
            return False
        if channels.setdefault(found[1], found[2]) != found[2]:
            return False
        kinds.add(found[0])
    of_these = {
        number
        for number, name in pins.items()
        for other in pins.values()
        if (found := _odd_word(name, other)) and channels.get(found[1]) == found[2]
    }
    is_exchange = channels.keys() == {*channels.values()}
    return is_exchange and len(kinds) > 1 and of_these == {number for number, _own, _ in swapped}


def _is_tied(pin: NamedPin, pins: Mapping[str, str], part: KnownPart) -> bool:
    """Whether somebody named a pin after the rail that it is tied to, such as a FSEL on GND.

    The real pins of that rail are right then, and no other pin has the name from KiCad.
    """
    _number, own, right = pin
    return (
        is_rail(own)
        and not any(same_name(right, name) for name in pins.values())
        and all(
            same_name(pins.get(number, ""), own)
            for number, name in part.pins.items()
            if same_name(name, own)
        )
    )


def _says_nothing(name: str) -> bool:
    return is_blank(name) or is_unconnected(name)


def _has_a_supply_for_each(part: KnownPart, own: str, right: str) -> bool:
    """Whether two grounds belong to two supplies, as in a chip that keeps its sides apart."""
    odd = _odd_word(own, right)
    supplies = [name for name in part.pins.values() if is_rail(name) and not is_ground(name)]
    pairs = (_odd_word(one, other) for one in supplies for other in supplies)
    return odd is not None and any(pair is not None and pair[1:] == odd[1:] for pair in pairs)


def _is_another_ground(pin: NamedPin, part: KnownPart) -> bool:
    _number, own, right = pin
    are_grounds = is_ground(own) and is_ground(right)
    return are_grounds and not _has_a_supply_for_each(part, own, right)


def _really_swapped(
    swapped: Iterable[NamedPin], pins: Mapping[str, str], part: KnownPart
) -> tuple[NamedPin, ...]:
    """The pins that are elsewhere, if at least one of them has a name here and there.

    A ground that KiCad calls after another ground is none of them, if the two are one.
    """
    left = tuple(
        pin
        for pin in swapped
        if not _is_tied(pin, pins, part) and not _is_another_ground(pin, part)
    )
    named = any(not _says_nothing(own) and not _says_nothing(right) for _pin, own, right in left)
    return left if named else ()


def _has_its_own_numbers(part: KnownPart, footprint: FootprintId) -> bool:
    """Whether the pads of a footprint that somebody drew may have other numbers than the part.

    Then the symbol belongs to this footprint, and KiCad's says nothing about it. That is common
    for modules, LEDs and transistors. The pads of a chip have the numbers from its datasheet.
    """
    return (
        len(part.pins) <= _MOST_PINS_OF_A_TRANSISTOR
        or _NUMBERS_OF_ITS_OWN.match(part.name) is not None
        or _A_MODULE.search(str(footprint)) is not None
    )


def _counts_alike(part: KnownPart, pins: Mapping[str, str]) -> bool:
    """Whether nearly all pins are where KiCad has them. Then the others are mistakes."""
    same = sum(same_name(name, part.pins.get(number, "")) for number, name in pins.items())
    return len(part.pins) >= _FEWEST_FOR_AN_ORDER and same >= _NEARLY_ALL * len(part.pins)


def _shapes(names: Iterable[str]) -> set[str]:
    """The shapes of packages that names tell. A chip can have other pins in another one."""
    return {shape for name in names for shape, word in _SHAPES.items() if word.search(name)}


def _can_be_compared(
    part: KnownPart,
    pins: Mapping[str, str],
    footprint: FootprintId,
    *,
    is_kicads: bool,
    through_hole: bool,
) -> bool:
    is_alike = _counts_alike(part, pins)
    if len(part.pins.keys() ^ pins.keys()) > 1 and not is_alike:
        return False
    if _LEADS_AT_ITS_ENDS.search(footprint.name):
        return part.is_meant_for(footprint)
    if is_kicads:
        return part.comes_in(footprint)
    shapes, known = _shapes([footprint.name]), _shapes(part.packages)
    if shapes and known and shapes.isdisjoint(known):
        return False
    if through_hole and part.packages and not any(map(_THROUGH_HOLE.search, part.packages)):
        return False
    return is_alike or not _has_its_own_numbers(part, footprint)


def pins_elsewhere(
    names: Iterable[str],
    pins: Mapping[str, str],
    footprint: FootprintId,
    *,
    is_kicads: bool,
    through_hole: bool = False,
) -> tuple[KnownPart, tuple[NamedPin, ...]] | None:
    """The part in KiCad's library with this name, and its pins that a symbol has elsewhere.

    The first name that KiCad knows counts. If several of KiCad's symbols have it, one that
    agrees is enough. ``is_kicads`` says whether the footprint is one of KiCad's own, and
    ``through_hole`` whether all of its pads have holes: a chip that only comes without leads for
    them sits on a module there, which has pins of its own.
    """
    if len(pins) < FEWEST_PINS:
        return None
    for name in names:
        known = [
            part
            for part in _known_parts().find(name)
            if _can_be_compared(
                part, pins, footprint, is_kicads=is_kicads, through_hole=through_hole
            )
        ]
        if known:
            found = [
                (part, _really_swapped(compare_pins(pins, part.pins).swapped, pins, part))
                for part in known
            ]
            part, swapped = min(found, key=lambda one: len(one[1]))
            is_harmless = (
                _counts_from_another_number(swapped)
                or _only_other_lines(part, swapped)
                or _only_other_channels(pins, swapped)
            )
            return (part, swapped) if swapped and not is_harmless else None
    return None


def pins_of_known_part(names: Iterable[str], footprint: FootprintId) -> KicadsPins | None:
    """The pins of a part in this package, going by KiCad's own symbol, or None without one."""
    for name in names:
        if known := [part for part in _known_parts().find(name) if part.is_meant_for(footprint)]:
            pins = [(number, pin) for part in known for number, pin in part.pins.items()]
            return KicadsPins(
                frozenset(number for number, pin in pins if not is_unconnected(pin)),
                max((int(number) for number, _pin in pins if number.isdecimal()), default=0),
            )
    return None
