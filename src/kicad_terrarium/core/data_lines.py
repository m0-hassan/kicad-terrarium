"""Two data lines that are swapped on their way from one part to another.

The names tell it: those of the pins, those of the nets, and what KiCad's symbols say that a
processor's pin can do. ``DEVELOPMENT.md`` says what each rule leaves out.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from functools import partial
from typing import NamedTuple

from kicad_terrarium.core.matching import Problem, listed, number_order, numbered
from kicad_terrarium.core.models import DiagnosticLevel
from kicad_terrarium.core.net_names import (
    is_ground_net,
    is_supply_net,
    is_unnamed,
    short_name,
)
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin
from kicad_terrarium.core.part_values import ohms
from kicad_terrarium.core.pin_names import is_unconnected

Functions = Mapping[str, Mapping[str, Sequence[str]]]


class _Pair(NamedTuple):
    """Two lines that belong together. If they are fixed, no program can exchange them."""

    first: re.Pattern[str]
    second: re.Pattern[str]
    is_fixed: bool


def _word(names: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Z])({names})(?![A-Z+-])", re.IGNORECASE)


_I2C = _Pair(_word("SDA"), _word("SCL"), is_fixed=False)
_SPI = _Pair(_word("MISO|CIPO"), _word("MOSI|COPI"), is_fixed=False)
_PAIRS = (
    _I2C,
    _Pair(_word("SWDIO"), _word("SWCLK"), is_fixed=True),
    _Pair(_word(r"(USB|U)?(D\+|DP)"), _word("(USB|U)?(D-|DM|DN)"), is_fixed=True),
    _Pair(_word("CANH"), _word("CANL"), is_fixed=True),
)
_TO_THE_CHIP = re.compile(r"MOSI|COPI", re.IGNORECASE)
_FROM_THE_CHIP = re.compile(r"MISO|CIPO", re.IGNORECASE)
_INTO_IT = re.compile(r"S?DI|SI|S?DIN", re.IGNORECASE)
_OUT_OF_IT = re.compile(r"S?DO|SO|S?DOUT", re.IGNORECASE)
_CHOSEN = re.compile(r"N?S?CS\d?[NB]?|N?SS[NB]?|N?CE[NB]?|SYNC|SEL|LOAD", re.IGNORECASE)
_FOUR_LINES = re.compile(r"(QUAD|OCTO|HEXA|Q|X)SPI", re.IGNORECASE)
_PORT = re.compile(r"[PR][A-L]\d+|P\d+|GP(IO)?\d+|IO\d+", re.IGNORECASE)
_NO_DIRECTION = {"passive", "unspecified"}
_SPI_LINE = re.compile(r"(MOSI|COPI)|MISO|CIPO", re.IGNORECASE)
_USB_PINS = (
    re.compile(r"(USB_?|U)?D[P+]", re.IGNORECASE),
    re.compile(r"(USB_?|U)?D[MN-]", re.IGNORECASE),
)
_QWIIC = re.compile(r"QWIIC|STEMMA[ _-]?QT", re.IGNORECASE)
_LIKE_QWIIC = re.compile(r"[SB]M04B-SRSS|AFC10-S04|1X04_1MM", re.IGNORECASE)
_SMALL_PLUG = re.compile(rf"JST|{_LIKE_QWIIC.pattern}", re.IGNORECASE)
_ONLY_A_PLUG = re.compile(
    rf"({_QWIIC.pattern})([ _-]?(CONN|PLUG|SOCKET|SMD|RA)\w*)*", re.IGNORECASE
)
_PLUG = re.compile(r"(J|P|X|CN|CON|USB)\d", re.IGNORECASE)
_PROTECTS = re.compile(r"PROTECTION|ESD|TVS", re.IGNORECASE)
_OHMS_OF_A_PULL_UP = 1_000
_MOST_CONTACTS = 6
_MOST_PINS_ON_THE_WAY = 10
_LONGEST_WAY = 3


class _Ends(NamedTuple):
    """A part's pins for each of two lines. ``is_named`` if they have no other function."""

    first: list[Pin]
    second: list[Pin]
    is_named: bool


def pins_on(netlist: Netlist, pins: Iterable[Pin]) -> str:
    """Each pin with its name and its net, in one row if they share both."""
    same: dict[tuple[str, str], list[str]] = {}
    for pin in pins:
        same.setdefault((pin.name, pin.net), []).append(pin.number)
    return listed(
        [
            f"{numbered('pin', numbers)} ({name}) {'is' if len(numbers) == 1 else 'are'} on "
            f"{netlist.called(net)}"
            for (name, net), numbers in same.items()
        ]
    )


def _spi_lines(name: str) -> set[str]:
    """Which data lines of SPI a net or a pin is named for: the one to the chips or from them."""
    found = () if is_unnamed(name) else _SPI_LINE.finditer(short_name(name))
    return {"to" if line[1] else "from" for line in found}


def _is_same_spi_line(net: str, name: str) -> bool:
    return _spi_lines(name) == _spi_lines(net)


def _first_name(pin: Pin) -> str:
    """DI for DI(IO0), and SDI for SDI/SDA."""
    return re.split(r"[/(]", pin.name.replace("{slash}", "/"))[0].strip("~{} ")


def _has_a_port(pin: Pin) -> bool:
    return any(map(_PORT.fullmatch, re.split(r"[^A-Z0-9]+", pin.name.upper())))


def _joined(part: NetPart, net: str) -> Iterator[str]:
    """The nets that a part joins to one of its nets, with that one.

    A small resistor does, and so does a chip that has two pins with the same name for each line.
    A large resistor pulls a line up. If several do, the lines meet at the supply, whatever that is
    called.
    """
    if part.is_resistor:
        if (ohms(part.value) or 0) < _OHMS_OF_A_PULL_UP:
            yield from (pin.net for pin in part.pins)
    elif len(part.pins) <= _MOST_PINS_ON_THE_WAY:
        often = Counter(pin.name for pin in part.pins)
        names = {pin.name for pin in part.pins if pin.net == net and often[pin.name] == 2}
        lines = {name for name in names if len(name) > 1 and not is_unconnected(name)}
        yield from (pin.net for pin in part.pins if pin.name in lines)


def _in_words(pin: Pin, function: str) -> str:
    """A pin with its name, and with the function that counts here if that is another one."""
    name = pin.only_name or _first_name(pin)
    return (
        f"pin {pin.number} ({name})"
        if function in {name, ""}
        else (f"pin {pin.number} ({name}, {function})")
    )


class DataLines:
    """The rules for data lines. ``functions`` has what else the pins of each part can do."""

    def __init__(self, netlist: Netlist, functions: Functions) -> None:
        self.netlist = netlist
        self.functions = functions
        self._ways: dict[tuple[str, str], frozenset[str]] = {}

    def check(self, part: NetPart) -> Iterator[Problem]:
        """What is wrong with the data lines of a part.

        One that protects them may have them in any order.
        """
        if _PROTECTS.search(part.symbol):
            return
        for rule in (self._crossed, self._named, self._spi, self._qwiic):
            yield from rule(part)

    def _names(self, part: NetPart, pin: Pin) -> list[str]:
        """All names of a pin, and what else it can do."""
        others = self.functions.get(part.reference, {}).get(pin.number, ())
        return [*re.split(r"[/,;|()\s]+", pin.name.replace("{slash}", "/")), *others]

    def _along(self, net: str, part: NetPart) -> frozenset[str]:
        """A net, and those that its line runs on to behind resistors and chips that protect it."""
        key = net, part.reference
        if key not in self._ways:
            found, edge = {net}, {net}
            for _step in range(_LONGEST_WAY):
                edge = {end for here in edge for end in self._next(here, part)} - found
                found |= edge
            self._ways[key] = frozenset(found)
        return self._ways[key]

    def _next(self, net: str, part: NetPart) -> Iterator[str]:
        if is_ground_net(net) or is_supply_net(net):
            return
        for reference in self.netlist.others(net, part) - self.netlist.doubled.keys():
            for end in _joined(self.netlist.parts[reference], net):
                if end and not is_ground_net(end) and not is_supply_net(end):
                    yield end

    def _named(self, part: NetPart) -> Iterator[Problem]:
        """Two lines that are swapped. If only one of the two is, a label may just be odd.

        So may both, if the pin at the other end has the same name as this one.
        """
        for pair in _PAIRS:
            wrong: list[Pin] = []
            is_sure = False
            for own, other in (pair[:2], pair[1::-1]):
                for pin in part.pins:
                    if not self._is_swapped(pin, own, other):
                        continue
                    if not self.netlist.others(pin.net, part):
                        continue
                    differs = self._is_named_for(pin, part, other.search, pair)
                    if differs or not self._is_named_for(pin, part, own.search, pair):
                        wrong.append(pin)
                        is_sure = is_sure or differs
            if len({pin.net for pin in wrong}) > 1:
                yield self._swapped(wrong, is_sure=is_sure)

    def _is_swapped(self, pin: Pin, own: re.Pattern[str], other: re.Pattern[str]) -> bool:
        name, net = pin.only_name, short_name(pin.net)
        is_named = bool(pin.net) and not is_unnamed(pin.net)
        says_own = own.search(name) and not other.search(name)
        return is_named and bool(says_own and other.search(net) and not own.search(net))

    def _swapped(self, pins: list[Pin], *, is_sure: bool) -> Problem:
        what = pins_on(self.netlist, pins)
        if is_sure:
            return "error", "swapped-lines", what
        return "question", "swapped-lines", f"{what}. Are the pins swapped, or only the labels?"

    def _is_named_for(
        self, pin: Pin, part: NetPart, says: Callable[[str], object], pair: _Pair
    ) -> bool:
        """Whether a pin of another part at the other end has the function in the net's name.

        Many processors can have a function on any pin. If only the label of a net contradicts a
        chip, the label can be what is wrong. The pins for a fixed line are always the same ones.
        """
        for net in self._along(pin.net, part):
            for reference, end in self.netlist.nets[net]:
                if reference == part.reference:
                    continue
                if not _has_a_port(end):
                    names = [end.only_name]
                else:
                    names = self._names(self.netlist.parts[reference], end) if pair.is_fixed else []
                if any(map(says, names)):
                    return True
        return False

    def _crossed(self, part: NetPart) -> Iterator[Problem]:
        """Two lines that lead to each other's pins of another part, as far as names tell.

        ``_named`` goes by the names of nets. This is for nets that say nothing, for lines with
        something in between, and for a processor whose pins have other names.
        """
        for pair in (*_PAIRS, _SPI):
            own = self._ends(part, pair)
            if own is None or (pair is _SPI and _PLUG.match(part.reference)):
                continue
            pins = [*own.first, *own.second]
            nets = {net for pin in pins for net in self._along(pin.net, part)}
            near = {name for net in nets for name in self.netlist.others(net, part)}
            for name in sorted(near, key=number_order):
                other = self.netlist.parts[name]
                far = self._far_ends(other, pair)
                if far is None or not far.is_named or name in self.netlist.doubled:
                    continue
                if _PROTECTS.search(other.symbol):
                    continue
                back = self._ends(other, pair), self._far_ends(part, pair)
                is_looked_at = len(other.pins) != 2
                is_twice = is_looked_at and all(ends and ends.is_named for ends in back)
                if is_twice and number_order(name) < number_order(part.reference):
                    continue
                if led := self._led_astray(part, own, far):
                    yield self._lead_to_each_other(part, pair, led, name, is_sure=own.is_named)

    def _led_astray(self, part: NetPart, own: _Ends, far: _Ends) -> list[tuple[Pin, Pin]]:
        """Each pin with the one that it leads to, if both lines are wrong and neither is right."""

        def lead(pins: list[Pin], ends: list[Pin]) -> list[tuple[Pin, Pin]]:
            return [
                (pin, end) for pin in pins for end in ends if end.net in self._along(pin.net, part)
            ][:1]

        if lead(own.first, far.first) or lead(own.second, far.second):
            return []
        led = [*lead(own.first, far.second), *lead(own.second, far.first)]
        return led if len(led) == 2 else []

    def _lead_to_each_other(
        self, part: NetPart, pair: _Pair, led: list[tuple[Pin, Pin]], name: str, *, is_sure: bool
    ) -> Problem:
        said = []
        for (pin, end), line in zip(led, pair[:2], strict=True):
            function = next((word for word in self._names(part, pin) if line.search(word)), "")
            said.append(f"{_in_words(pin, function)} leads to pin {end.number} ({end.name})")
        what = f"{listed(said)} of {name}"
        if is_sure or pair.is_fixed:
            return "error", "swapped-lines", what
        what += ". That only works if the program moves both lines itself. Is it meant to?"
        return "question", "swapped-lines", what

    def _ends(self, part: NetPart, pair: _Pair) -> _Ends | None:
        """A part's pins for two lines, or nothing if it isn't clear which ones they are.

        A switch or a hub has several, and can turn the lines itself. A processor can have one of
        its functions on several pins, but no pin with both. Pins whose net has the name of the
        other line are left to ``_named``.
        """
        ends: list[list[Pin]] = []
        is_named = True
        for own, other in (pair[:2], pair[1::-1]):
            pins = [pin for pin in part.pins if pin.net and own.search(pin.name)]
            if len({pin.net for pin in pins}) > 1:
                return None
            is_named = is_named and any(pin.only_name and not _has_a_port(pin) for pin in pins)
            if any(not is_unnamed(pin.net) and other.search(short_name(pin.net)) for pin in pins):
                return None
            names = [(pin, self._names(part, pin)) for pin in pins or part.pins if pin.net]
            ends.append(
                [
                    pin
                    for pin, said in names
                    if any(map(own.search, said))
                    and not any(map(other.search, said))
                    and not (pair is _SPI and any(map(_FOUR_LINES.search, said)))
                ]
            )
        first, second = ends
        nets = {pin.net for pin in first}, {pin.net for pin in second}
        if not first or not second or not nets[0].isdisjoint(nets[1]):
            return None
        return _Ends(first, second, is_named)

    def _far_ends(self, part: NetPart, pair: _Pair) -> _Ends | None:
        """The pins that lines from another part can lead to. For SPI, only a chip has some."""
        return self._ends_of_a_chip(part) if pair is _SPI else self._ends(part, pair)

    def _ends_of_a_chip(self, part: NetPart) -> _Ends | None:
        """The output and the input for data of a chip that another one selects over SPI.

        Pins whose net has the name of the other line are left to ``_spi``.
        """
        if self._selected(part) != "error":
            return None
        ends = [
            [
                pin
                for pin in part.pins
                if pin.net and any(name.fullmatch(_first_name(pin)) for name in names)
            ]
            for names in ((_FROM_THE_CHIP, _OUT_OF_IT), (_TO_THE_CHIP, _INTO_IT))
        ]
        wrong = [_spi_lines(pin.net) for pins in ends for pin in pins]
        if [len({pin.net for pin in pins}) for pins in ends] != [1, 1]:
            return None
        if wrong[0] == {"to"} or wrong[-1] == {"from"}:
            return None
        return _Ends(ends[0], ends[1], is_named=True)

    def _spi(self, part: NetPart) -> Iterator[Problem]:
        """The two data lines of SPI. Unlike those of a UART, they never cross.

        A pin called SDI is an input. On a chip that somebody else selects, it belongs on MOSI, but
        on the one that selects the others, it belongs on MISO.
        """
        level = self._selected(part)
        if pins := self._swapped_spi(part, has_inputs=level == "error"):
            is_sure = any(
                self._is_named_for(pin, part, partial(_is_same_spi_line, pin.net), _SPI)
                for pin in pins
            )
            yield self._swapped(pins, is_sure=is_sure)
        elif level == "question" and (pins := self._swapped_spi(part, has_inputs=True)):
            what = f"{pins_on(self.netlist, pins)}. That is right only for the chip that selects"
            yield "question", "swapped-lines", f"{what} the others. Is it that one?"

    def _swapped_spi(self, part: NetPart, *, has_inputs: bool) -> list[Pin]:
        """The pins on the wrong data line. With ``has_inputs``, SDI is one from MOSI."""
        into, out = (
            [
                pin
                for pin in part.pins
                if _spi_lines(pin.net) == {line}
                and (
                    names.fullmatch(_first_name(pin))
                    or (has_inputs and others.fullmatch(_first_name(pin)))
                )
            ]
            for names, others, line in (
                (_TO_THE_CHIP, _INTO_IT, "from"),
                (_FROM_THE_CHIP, _OUT_OF_IT, "to"),
            )
        )
        is_used = all(
            any(self.netlist.others(pin.net, part) for pin in pins) for pins in (into, out)
        )
        return [*into, *out] if is_used else []

    def _selected(self, part: NetPart) -> DiagnosticLevel | None:
        """How sure it is that another chip selects this one: an error, a question, or not at all.

        A symbol from the web often doesn't say that the pin is an input. Then it can also be a
        bridge from USB, which selects others itself. One of a processor's many names says nothing.
        """
        kinds: set[str] = set()
        for pin in part.pins:
            words = re.split(r"[^A-Z0-9]+", pin.name.upper())
            if any(map(_CHOSEN.fullmatch, words)) and not _has_a_port(pin):
                kinds.add(pin.kind)
        if "input" in kinds:
            return "error"
        if all(any(line.fullmatch(_first_name(pin)) for pin in part.pins) for line in _USB_PINS):
            return None
        return "question" if kinds & _NO_DIRECTION else None

    def _qwiic(self, part: NetPart) -> Iterator[Problem]:
        """The order that the cables of SparkFun and Adafruit have for I2C and its power.

        A whole module can have the same name, but it stands on a pin header. So it is only an error
        if the name and the shape fit, and a question if one of them does.
        """
        place = part.footprint.partition(":")[2]
        text = f"{part.symbol} {part.value} {place}"
        nets = {pin.number: pin.net for pin in part.pins}
        four = [nets.get(number, "") for number in "1234"]
        is_named = _QWIIC.search(text) is not None
        is_one = is_named and _SMALL_PLUG.search(place) is not None
        may_be_one = any(map(_ONLY_A_PLUG.fullmatch, (part.value.strip(), place)))
        may_be_one = may_be_one or _LIKE_QWIIC.search(text) is not None
        if not (is_one or may_be_one) or "" in four or len(nets) > _MOST_CONTACTS:
            return
        places = [
            next((place for place, net in enumerate(four) if says(short_name(net))), None)
            for says in (is_ground_net, _I2C.first.search, _I2C.second.search)
        ]
        ground, data, clock = places
        if ground is None or (ground == 0 and data in {None, 2} and clock in {None, 3}):
            return
        what = f"pins 1 to 4 are on {listed([self.netlist.called(net) for net in four])}"
        order = "Qwiic and STEMMA QT cables have GND, 3.3V, SDA and SCL there"
        if is_one:
            yield "error", "plug-order", f"{what}, but {order}"
        elif data is not None and clock is not None:
            yield "question", "plug-order", f"{what}. {order}. Is it for one of them?"
