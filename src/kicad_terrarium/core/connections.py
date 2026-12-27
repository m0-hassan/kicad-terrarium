"""Connections that are wrong on nearly every board, and that KiCad's rule check lets pass.

KiCad only knows which kinds of pins may meet. The names of pins and nets say more: a pin
called GND doesn't belong on +5V. Each rule here comes from mistakes that people described
when they corrected a published board. ``DEVELOPMENT.md`` says what each one leaves out.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from functools import partial
from types import MappingProxyType

from kicad_terrarium.core.diodes import ANODE, CATHODE
from kicad_terrarium.core.matching import (
    Problem,
    in_rows,
    listed,
    number_order,
    numbered,
    shortened,
    works_both_ways,
)
from kicad_terrarium.core.models import DiagnosticLevel
from kicad_terrarium.core.net_names import (
    is_ground_net,
    is_negative_net,
    is_supply_net,
    is_unnamed,
    short_name,
)
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin
from kicad_terrarium.core.part_values import ohms
from kicad_terrarium.core.pin_names import is_ground, is_thermal_pad

_GROUND_PIN = re.compile(r"[ADPS]?GND[AD]?\d*", re.IGNORECASE)
_LOWEST_PIN = re.compile(r"VSS[AD]?\d*", re.IGNORECASE)
_SUPPLY_PIN = re.compile(r"[AD]?V(CC|DD)(A|IO|\d)*|VCCIO|VDDIO|V\+", re.IGNORECASE)
_NEGATIVE_PIN = re.compile(r"V-|VEE|-V.*|VNEG", re.IGNORECASE)
_A_PLUG = re.compile(r"(J|P|X|CN|CON|USB)\d", re.IGNORECASE)
_LINES = tuple(
    tuple(re.compile(rf"(?<![A-Z])({words})(?![A-Z+-])", re.IGNORECASE) for words in pair)
    for pair in (
        ("SDA", "SCL"),
        ("SWDIO", "SWCLK"),
        (r"(USB|U)?(D\+|DP)", "(USB|U)?(D-|DM|DN)"),
        ("CANH", "CANL"),
    )
)
_DATA, _CLOCK = _LINES[0]
_TO_THE_CHIP = re.compile(r"MOSI|COPI", re.IGNORECASE)
_FROM_THE_CHIP = re.compile(r"MISO|CIPO", re.IGNORECASE)
_INTO_IT = re.compile(r"S?DI|SI|S?DIN", re.IGNORECASE)
_OUT_OF_IT = re.compile(r"S?DO|SO|S?DOUT", re.IGNORECASE)
_CHOSEN = re.compile(r"N?S?CS\d?[NB]?|N?SS[NB]?|N?CE[NB]?|SYNC|SEL|LOAD", re.IGNORECASE)
_PORT = re.compile(r"[PR][A-L]\d+|P\d+|GP(IO)?\d+|IO\d+", re.IGNORECASE)
_NO_DIRECTION = {"passive", "unspecified"}
_SPI_LINE = re.compile(r"(MOSI|COPI)|MISO|CIPO", re.IGNORECASE)
_QWIIC = re.compile(r"QWIIC|STEMMA[ _-]?QT", re.IGNORECASE)
_LIKE_QWIIC = re.compile(r"[SB]M04B-SRSS|AFC10-S04|1X04_1MM", re.IGNORECASE)
_SMALL_PLUG = re.compile(rf"JST|{_LIKE_QWIIC.pattern}", re.IGNORECASE)
_ONLY_A_PLUG = re.compile(
    rf"({_QWIIC.pattern})([ _-]?(CONN|PLUG|SOCKET|SMD|RA)\w*)*", re.IGNORECASE
)
_SURELY_A_SUPPLY = re.compile(
    r"\d+V|V(CC|DD|BUS|BAT|SYS|MOT)|\+(BAT|HV|PWR|V(DC)?$|\d)", re.IGNORECASE
)
_USB_PINS = (
    re.compile(r"(USB_?|U)?D[P+]", re.IGNORECASE),
    re.compile(r"(USB_?|U)?D[MN-]", re.IGNORECASE),
)
_MOST_CONTACTS = 6
_FEWEST_ON_A_JOINED_NET = 3
_DIODE = re.compile(r"(D|LED|CR|ZD|TVS)\d", re.IGNORECASE)
_LED = re.compile(r"(?<![A-Z])LED(?![A-Z])", re.IGNORECASE)
_ELECTROLYTIC = re.compile(r"C_Polarized|CP(_|$)", re.IGNORECASE)
_RESISTOR = re.compile(r"R\d")
_CAPACITOR = re.compile(r"C\d")
_FEWEST_IN_A_STAR = 3
_SHIELD = re.compile(r"CHASSIS|SHIELD|CASE|EARTH|(?<![A-Z])PE(?![A-Z])", re.IGNORECASE)
_TWO_ENDS = re.compile(r"(R|C|L|FB|F|D)\d")
_CHIP = re.compile(r"(U|IC|Q|D)\d")
_CONTROLS = re.compile(r"(U|IC|Q)\d")
_VOLTAGE = re.compile(r"\+?(\d+)(?:V(\d*)|\.(\d+)V)", re.IGNORECASE)
_FEEDS = re.compile(r"(J|P|X|CN|CON|BT|BAT|TP|H|L|FB|F|Q|T|JP|SW|S|K|M|MOD|A|NT|PS)\d")
_FEEDS_BY_SYMBOL = re.compile(r"Conn|Jumper|Switch|SW_|Battery|TestPoint", re.IGNORECASE)
_FEEDS_A_DIODE = re.compile(r"(J|P|X|CN|CON|USB|BT|BAT|L|FB|F|T|JP|SW|S|K|U)\d")
_GIVES_POWER = re.compile(r"OUT|VO|SW|LX|REG|\d+V", re.IGNORECASE)
_OUTPUTS = {"power_out", "output"}
_NOT_FITTED = re.compile(r"DN[PIF]|N\.?C|N/?[AF]|NO.?POP", re.IGNORECASE)
_SAYS_NOT_FITTED = re.compile(r"(?<![A-Z])DN[PIF](?![A-Z])", re.IGNORECASE)
_NOTHING = re.compile(r"0+([.,]0+)?\s*(R0*|Ω|ohms?)?(?![\w.,])", re.IGNORECASE)
_ALMOST_NOTHING = re.compile(r"0*[.,]?0*\d?\s*(R|m|Ω|ohms?)?\d*", re.IGNORECASE)
_AT_MOST_100_OHMS = re.compile(r"(100|\d{1,2}([.,]\d+)?)\s*(R|Ω|ohms?)?\d*", re.IGNORECASE)
_OF_A_USB_DEVICE = 5_100
_AT_MOST_OFF = 0.2


def _only_name(pin: Pin) -> str:
    """A pin's name, or nothing if it lists several, because then any of them may count."""
    name = pin.name.replace("{slash}", "/").strip()
    return "" if re.search(r"[/,;|()\s]", name) else name


def _spi_lines(name: str) -> set[str]:
    """Which data lines of SPI a net or a pin is named for: the one to the chips or from them."""
    found = () if is_unnamed(name) else _SPI_LINE.finditer(short_name(name))
    return {"to" if line[1] else "from" for line in found}


def _is_same_spi_line(net: str, name: str) -> bool:
    return _spi_lines(name) == _spi_lines(net)


def _first_name(pin: Pin) -> str:
    """DI for DI(IO0), and SDI for SDI/SDA."""
    return re.split(r"[/(]", pin.name.replace("{slash}", "/"))[0].strip("~{} ")


def _grounds(part: NetPart) -> list[Pin]:
    """VSS is ground, except for a chip that has a GND as well: there it can be a supply."""
    grounds = [pin for pin in part.pins if _GROUND_PIN.fullmatch(_only_name(pin))]
    return grounds or [pin for pin in part.pins if _LOWEST_PIN.fullmatch(_only_name(pin))]


def _has_a_ground(part: NetPart) -> bool:
    """Whether a part has a pin for ground, going by the names. That can be its thermal pad."""
    return any(
        (is_ground(pin.name) and not _NEGATIVE_PIN.fullmatch(_only_name(pin)))
        or is_ground_net(pin.name)
        or (is_thermal_pad(pin.name) and is_ground_net(pin.net))
        for pin in part.pins
    )


def _below_ground(part: NetPart) -> list[Pin]:
    """The pins at the lower end of a chip that can have ground, or a supply, at its upper one.

    An op-amp or an ECL chip can, but not with a pin for ground, and a supply above ground doesn't
    belong at the lower end. Early chips such as the 4004 have VDD there and VSS above.
    """
    supplies = [pin for pin in part.pins if _SUPPLY_PIN.fullmatch(_only_name(pin))]
    if supplies and all(is_negative_net(pin.net) for pin in supplies):
        return supplies
    lower = [pin for pin in part.pins if pin.net and _NEGATIVE_PIN.fullmatch(_only_name(pin))]
    can_be = not any(is_ground_net(pin.net) or is_supply_net(pin.net) for pin in lower)
    return lower if can_be and not _has_a_ground(part) else []


def _lives_off_its_data(part: NetPart) -> bool:
    """Whether a sensor gets its power from its only wire, DQ. Then its supply pin is on ground."""
    names = {_only_name(pin).upper() for pin in part.pins}
    return "DQ" in names and len({pin.net for pin in part.pins} - {""}) == 2


def _doubles_a_voltage(part: NetPart) -> bool:
    """Whether a charge pump is turned round. Then its ground pin takes the supply."""
    nets = {_only_name(pin).upper(): pin.net for pin in part.pins}
    outputs = [nets.get(name, "") for name in ("OUT", "VOUT")]
    return {"CAP+", "CAP-"} <= nets.keys() and any(map(is_ground_net, outputs))


def _names_of(parts: list[NetPart]) -> str:
    """Q1 (BC847), or Q1 and Q2 (BC847) if both have the same value."""
    [value, *others] = {part.value.strip("~ ") for part in parts}
    names = in_rows(part.reference for part in parts)
    return f"{names} ({value})" if value and not others else names


def suits_other_way(kind: str, anode: str, cathode: str) -> bool:
    """Whether a diode with these nets makes more sense the other way round.

    ``kind`` has all its names. Only an LED leads to ground, and everything else away from it.
    """
    if _LED.search(kind):
        return is_ground_net(anode) or is_supply_net(cathode)
    return is_ground_net(cathode)


class _Connections:
    def __init__(
        self,
        netlist: Netlist,
        cathodes: Mapping[str, str | None],
        turned: Collection[str],
        stand_ins: Collection[str],
    ) -> None:
        self.netlist = netlist
        self.cathodes = cathodes
        self.turned = turned
        self.stand_ins = stand_ins
        self.parts = [
            part
            for part in netlist.parts.values()
            if part.fitted
            and part.on_board
            and part.reference not in netlist.doubled
            and not _NOT_FITTED.fullmatch(part.value.strip())
            and not _SAYS_NOT_FITTED.search(part.value)
        ]
        self.joined = self._find_joined_supplies()

    def _called(self, net: str) -> str:
        return self.netlist.labels.get(net, net)

    def _others(self, net: str, part: NetPart) -> set[str]:
        """The other parts on a net."""
        return self.netlist.parts_on(net) - {part.reference}

    def _is_cathode(self, part: NetPart, pin: Pin) -> bool:
        """Whether a pin is the cathode, going by the drawing if that is known."""
        if part.reference in self.cathodes:
            return pin.number == self.cathodes[part.reference]
        return pin.name.upper() in CATHODE

    def _is_anode(self, part: NetPart, pin: Pin) -> bool:
        if part.reference in self.cathodes:
            return self.cathodes[part.reference] not in {None, pin.number}
        return pin.name.upper() in ANODE

    def _behind(self, net: str, part: NetPart) -> Iterator[str]:
        """A net, and what the resistors on it lead to."""
        yield net
        for reference in self._others(net, part):
            pins = self.netlist.parts[reference].pins
            if _RESISTOR.match(reference) and len(pins) == 2:
                yield from (pin.net for pin in pins if pin.net not in {"", net})

    def check(self) -> Iterator[Problem]:
        """What is wrong with each part, said once for parts with the same mistake."""
        found: dict[Problem, list[NetPart]] = defaultdict(list)
        for part in self.parts:
            rules: tuple[Callable[[NetPart], Iterator[Problem]], ...]
            if len(part.pins) == 2:
                rules = (self._bridged, self._diode, self._electrolytic)
            else:
                rules = (self._supply, self._lines, self._spi, self._qwiic, self._usb_c)
            for rule in (self._doubled, self._crossed, *rules):
                for problem in rule(part):
                    found[problem].append(part)
        for (level, code, message), parts in found.items():
            yield level, code, f"{_names_of(parts)}: {message}"
        yield from self._joined_supplies()
        yield from self._split_supplies()
        yield from self._lost_grounds()

    def _pins_on(self, pins: Iterable[Pin]) -> str:
        """Each pin with its name and its net, in one row if they share both."""
        same: dict[tuple[str, str], list[str]] = {}
        for pin in pins:
            same.setdefault((pin.name, pin.net), []).append(pin.number)
        return listed(
            [
                f"{numbered('pin', numbers)} ({name}) {'is' if len(numbers) == 1 else 'are'} on "
                f"{self._called(net)}"
                for (name, net), numbers in same.items()
            ]
        )

    def _supply(self, part: NetPart) -> Iterator[Problem]:
        """A pin for ground on a supply, or the other way round."""
        high = [
            pin for pin in _grounds(part) if pin.net not in self.joined and is_supply_net(pin.net)
        ]
        supplies = [pin for pin in part.pins if _SUPPLY_PIN.fullmatch(_only_name(pin))]
        low = [pin for pin in supplies if is_ground_net(pin.net)]
        is_exchanged = bool(high and low)
        if not is_exchanged:
            high = [] if _doubles_a_voltage(part) else high
            low = [] if _lives_off_its_data(part) else low
        if not high and not low:
            return
        wrong = [*high, *low, *_below_ground(part)]
        what = self._pins_on(sorted(wrong, key=part.pins.index))
        ask = self._other_reason(part, is_exchanged=is_exchanged)
        if ask:
            yield "question", "supply-mixed-up", f"{what}{ask}"
        else:
            yield "error", "supply-mixed-up", what

    def _other_reason(self, part: NetPart, *, is_exchanged: bool) -> str:
        """What else can explain a supply on the wrong pin, as the end of a question."""
        if not any(map(is_supply_net, self.netlist.nets)):
            return ", and nothing here has the name of a supply. Does the part need power?"
        if part.reference in self.stand_ins:
            place = part.footprint.partition(":")[2]
            return f", but it stands on {place}. Is it a module with its pins in another order?"
        if _below_ground(part):
            return ". Does it work below ground?"
        supplies = [pin for pin in part.pins if _SUPPLY_PIN.fullmatch(_only_name(pin))]
        if not _has_a_ground(part) and any(is_supply_net(pin.net) for pin in supplies):
            return ", and no pin is called ground. Is that the ground, in spite of the name?"
        is_plug = _A_PLUG.match(part.reference) or part.symbol.startswith("Connector")
        if is_plug and not is_exchanged:
            return ". Is this plug used for something else?"
        return ""

    def _find_joined_supplies(self) -> dict[str, list[NetPart]]:
        """Supplies that several kinds of parts have their ground on, so that both are one net.

        If any part has it on a real ground, there are two nets, and each of these is wrong for
        itself.
        """
        users: dict[str, list[NetPart]] = defaultdict(list)
        for part in self.parts:
            nets = {pin.net for pin in _grounds(part)}
            if any(map(is_ground_net, nets)):
                return {}
            for net in filter(is_supply_net, nets):
                users[net].append(part)
        return {
            net: parts
            for net, parts in users.items()
            if len({part.symbol for part in parts}) >= _FEWEST_ON_A_JOINED_NET
        }

    def _joined_supplies(self) -> Iterator[Problem]:
        for net, parts in self.joined.items():
            names = shortened(sorted((part.reference for part in parts), key=number_order))
            yield (
                "error",
                "supply-mixed-up",
                f"{names} have their pins for ground on {self._called(net)}, so ground and "
                "this supply are one net",
            )

    def _lines(self, part: NetPart) -> Iterator[Problem]:
        """Two lines that are swapped. If only one of the two is, a label may just be odd.

        So may both, if the pin at the other end has the same name as this one.
        """
        for first, second in _LINES:
            wrong: list[Pin] = []
            is_sure = False
            for own, other in ((first, second), (second, first)):
                for pin in part.pins:
                    if not self._is_swapped(pin, own, other) or not self._others(pin.net, part):
                        continue
                    differs = self._is_named_for(pin, part, other.search)
                    if differs or not self._is_named_for(pin, part, own.search):
                        wrong.append(pin)
                        is_sure = is_sure or differs
            if len({pin.net for pin in wrong}) > 1:
                yield self._swapped(wrong, is_sure=is_sure)

    def _crossed(self, part: NetPart) -> Iterator[Problem]:
        """Two lines that lead to each other's pins of another part, as far as names tell.

        ``_lines`` goes by the names of nets. This is for nets that say nothing, and for lines with
        a resistor in them.
        """
        for lines in _LINES:
            own = self._ends_of(part, *lines)
            there = [{*self._behind(pin.net, part)} for pin in own]
            near = {name for nets in there for net in nets for name in self._others(net, part)}
            for name in sorted(near, key=number_order):
                ends = self._ends_of(self.netlist.parts[name], *lines)
                if not ends or number_order(name) < number_order(part.reference):
                    continue
                is_crossed = ends[1].net in there[0] and ends[0].net in there[1]
                is_right = ends[0].net in there[0] or ends[1].net in there[1]
                if is_crossed and not is_right:
                    led = [
                        f"pin {pin.number} ({pin.name}) leads to pin {end.number} ({end.name})"
                        for pin, end in zip(own, reversed(ends), strict=True)
                    ]
                    yield "error", "swapped-lines", f"{listed(led)} of {name}"

    def _ends_of(
        self, part: NetPart, first: re.Pattern[str], second: re.Pattern[str]
    ) -> tuple[Pin, ...]:
        """A part's pins for two lines, or nothing if it doesn't have one net for each of them.

        A switch or a hub has several, and can turn the lines itself. Pins whose net has the name
        of the other line are left to ``_lines``.
        """
        ends = []
        for own, other in ((first, second), (second, first)):
            pins = [pin for pin in part.pins if own.search(pin.name)]
            clear = [pin for pin in pins if _only_name(pin) and pin.net]
            if not clear or len({pin.net for pin in pins}) > 1:
                return ()
            net = "" if is_unnamed(clear[0].net) else short_name(clear[0].net)
            if other.search(clear[0].name) or other.search(net):
                return ()
            ends.append(clear[0])
        return tuple(ends) if ends[0].net != ends[1].net else ()

    def _doubled(self, part: NetPart) -> Iterator[Problem]:
        """A number that two pins of a symbol share, although they lead to different nets.

        The mistake is in the symbol, so the message names no net. Then its parts share one.
        """
        nets: dict[str, dict[str, Pin]] = defaultdict(dict)
        for pin in part.pins if part.footprint else ():
            if pin.number and pin.net:
                nets[pin.number].setdefault(pin.net, pin)
        for number, pins in nets.items():
            if len(pins) > 1:
                often = "twice" if len(pins) == 2 else f"{len(pins)} times"
                names = dict.fromkeys(pin.name for pin in pins.values())
                called = f", as {listed([*names])}," if len(names) > 1 else ""
                yield (
                    "error",
                    "doubled-pin",
                    f"the symbol has pin {number} {often}{called} on different nets. A pad has "
                    "only one net",
                )

    def _swapped(self, pins: list[Pin], *, is_sure: bool) -> Problem:
        what = self._pins_on(pins)
        if is_sure:
            return "error", "swapped-lines", what
        return "question", "swapped-lines", f"{what}. Are the pins swapped, or only the labels?"

    def _is_named_for(self, pin: Pin, part: NetPart, says: Callable[[str], object]) -> bool:
        """Whether a pin of another part at the other end has the function in the net's name.

        Many processors can have a function on any pin. If only the label of a net contradicts a
        chip, the label can be what is wrong.
        """
        return any(
            says(_only_name(end))
            for net in self._behind(pin.net, part)
            for reference, end in self.netlist.nets[net]
            if reference != part.reference
            and not any(map(_PORT.fullmatch, re.split(r"[^A-Z0-9]+", end.name.upper())))
        )

    def _is_swapped(self, pin: Pin, own: re.Pattern[str], other: re.Pattern[str]) -> bool:
        name, net = _only_name(pin), short_name(pin.net)
        is_named = bool(pin.net) and not is_unnamed(pin.net)
        says_own = own.search(name) and not other.search(name)
        return is_named and bool(says_own and other.search(net) and not own.search(net))

    def _spi(self, part: NetPart) -> Iterator[Problem]:
        """The two data lines of SPI. Unlike those of a UART, they never cross.

        A pin called SDI is an input. On a chip that somebody else selects, it belongs on MOSI, but
        on the one that selects the others, it belongs on MISO.
        """
        level = self._selected(part)
        if pins := self._swapped_spi(part, has_inputs=level == "error"):
            is_sure = any(
                self._is_named_for(pin, part, partial(_is_same_spi_line, pin.net)) for pin in pins
            )
            yield self._swapped(pins, is_sure=is_sure)
        elif level == "question" and (pins := self._swapped_spi(part, has_inputs=True)):
            what = f"{self._pins_on(pins)}. That is right only for the chip that selects the others"
            yield "question", "swapped-lines", f"{what}. Is it that one?"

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
        is_used = all(any(self._others(pin.net, part) for pin in pins) for pins in (into, out))
        return [*into, *out] if is_used else []

    def _selected(self, part: NetPart) -> DiagnosticLevel | None:
        """How sure it is that another chip selects this one: an error, a question, or not at all.

        A symbol from the web often doesn't say that the pin is an input. Then it can also be a
        bridge from USB, which selects others itself. One of a processor's many names says nothing.
        """
        kinds: set[str] = set()
        for pin in part.pins:
            words = re.split(r"[^A-Z0-9]+", pin.name.upper())
            if any(map(_CHOSEN.fullmatch, words)) and not any(map(_PORT.fullmatch, words)):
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
            for says in (is_ground_net, _DATA.search, _CLOCK.search)
        ]
        ground, data, clock = places
        if ground is None or (ground == 0 and data in {None, 2} and clock in {None, 3}):
            return
        what = f"pins 1 to 4 are on {listed([self._called(net) for net in four])}"
        order = "Qwiic and STEMMA QT cables have GND, 3.3V, SDA and SCL there"
        if is_one:
            yield "error", "plug-order", f"{what}, but {order}"
        elif data is not None and clock is not None:
            yield "question", "plug-order", f"{what}. {order}. Is it for one of them?"

    def _usb_c(self, part: NetPart) -> Iterator[Problem]:
        """A socket that takes power. Its two resistors tell the charger to switch on.

        One whose ground is on a supply is for something else, such as testing cables.
        """
        pins = {pin.name.upper(): pin for pin in part.pins}
        if not {"CC1", "CC2", "VBUS"} <= pins.keys() or _CHIP.match(part.reference):
            return
        is_plug = "plug" in f"{part.symbol} {part.footprint} {part.value}".casefold()
        power = pins["VBUS"].net
        is_other = any(is_supply_net(pin.net) for pin in _grounds(part))
        if is_plug or is_other or not power or not self._others(power, part):
            return
        lost = {f"{part.reference}.{pins[name].number}" for name in ("CC1", "CC2")}
        if not lost.isdisjoint(self.netlist.lost):
            return
        first, second = pins["CC1"].net, pins["CC2"].net
        idle = [
            name
            for name, net in (("CC1", first), ("CC2", second))
            if not net or not self._others(net, part)
        ]
        if first and first == second:
            what = "CC1 and CC2 are on one net, so some cables give no power. "
            what += "Each needs 5.1k of its own to ground"
        elif len(idle) == 2:
            what = "CC1 and CC2 lead nowhere, so a USB-C charger gives no power. "
            what += "A device needs 5.1k to ground on each"
        elif idle:
            what = f"{idle[0]} leads nowhere, so a USB-C charger gives no power with the plug one "
            what += "way round. A device needs 5.1k to ground on CC1 and on CC2"
        elif odd := {
            name: value
            for name, net in (("CC1", first), ("CC2", second))
            if (value := self._odd_to_ground(net, part))
        }:
            what = f"{listed([*odd])} {'leads' if len(odd) == 1 else 'lead'} to ground over "
            what += f"{listed(sorted(set(odd.values())))}, so many USB-C chargers give no power. "
            what += "A device needs 5.1k on each"
        else:
            return
        yield "warning", "usb-c-resistors", what

    def _odd_to_ground(self, net: str, socket: NetPart) -> str:
        """The value of the resistor that leads a net to ground, if a USB device has another one.

        A second resistor or a chip on the net can make up for it.
        """
        others = [self.netlist.parts[name] for name in self._others(net, socket)]
        resistors = [part for part in others if _RESISTOR.match(part.reference)]
        if len(resistors) != 1 or any(_CONTROLS.match(part.reference) for part in others):
            return ""
        [resistor] = resistors
        is_there = resistor in self.parts and len(resistor.pins) == 2
        value = ohms(resistor.value) if is_there else None
        is_odd = value and abs(value - _OF_A_USB_DEVICE) > _AT_MOST_OFF * _OF_A_USB_DEVICE
        leads_to_ground = any(is_ground_net(pin.net) for pin in resistor.pins)
        return resistor.value.strip() if is_odd and leads_to_ground else ""

    def _bridged(self, part: NetPart) -> Iterator[Problem]:
        """A part that does nothing. A resistor of 0 ohms has the same net on both ends often."""
        first, second = part.pins
        if _RESISTOR.match(part.reference) and _NOTHING.match(part.value.strip()):
            return
        if first.net and first.net == second.net and _TWO_ENDS.match(part.reference):
            on = self._called(first.net)
            yield "warning", "bridged-part", f"both ends are on {on}, which has no effect"

    def _diode(self, part: NetPart) -> Iterator[Problem]:
        names = {pin.name.upper() for pin in part.pins}
        is_diode = names & (ANODE | CATHODE) or _DIODE.match(part.reference)
        if not is_diode or part.reference in self.turned:
            return
        anode = next((pin.net for pin in part.pins if self._is_anode(part, pin)), "")
        cathode = next((pin.net for pin in part.pins if self._is_cathode(part, pin)), "")
        if not anode or not cathode:
            return
        if _LED.search(part.symbol):
            from_ground = any(map(is_ground_net, self._behind(anode, part)))
            if from_ground and any(map(is_supply_net, self._behind(cathode, part))):
                yield (
                    "error",
                    "reversed-part",
                    "the anode leads to ground and the cathode to the supply, so nothing lights up",
                )
        elif is_supply_net(anode) and is_ground_net(cathode):
            is_fine = any(map(works_both_ways, (part.value, part.symbol.partition(":")[2])))
            if not _SURELY_A_SUPPLY.search(short_name(anode)):
                is_fine = is_fine or self._has_twin_the_other_way(part, anode, cathode)
            if not is_fine:
                yield (
                    "error",
                    "reversed-part",
                    f"the anode is on {self._called(anode)} and the cathode on "
                    f"{self._called(cathode)}, which shorts the supply",
                )

    def _has_twin_the_other_way(self, part: NetPart, anode: str, cathode: str) -> bool:
        """Whether another diode of the same kind goes back. Two like that limit a signal.

        That only makes sense on a signal, which can be called +IN or VIN like a supply.
        """
        for reference in self._others(anode, part) & self._others(cathode, part):
            twin = self.netlist.parts[reference]
            back = [pin.net for pin in twin.pins if self._is_anode(twin, pin)]
            if twin.value == part.value and len(twin.pins) == 2 and back:
                return back == [cathode]
        return False

    def _electrolytic(self, part: NetPart) -> Iterator[Problem]:
        if not _ELECTROLYTIC.search(part.symbol.partition(":")[2]):
            return
        ends = {pin.name if pin.name in {"+", "-"} else pin.number: pin.net for pin in part.pins}
        plus, minus = ends.get("+") or ends.get("1", ""), ends.get("-") or ends.get("2", "")
        if is_ground_net(plus) and is_supply_net(minus):
            yield (
                "error",
                "reversed-part",
                f"the plus side is on {self._called(plus)} and the minus side on "
                f"{self._called(minus)}",
            )

    def _split_supplies(self) -> Iterator[Problem]:
        """Two nets for one voltage, such as +3V3 and +3.3V, of which nothing feeds one."""
        nets: dict[float, list[str]] = defaultdict(list)
        for net in self.netlist.nets:
            if volts := _VOLTAGE.fullmatch(short_name(net)):
                nets[float(f"{volts[1]}.{volts[2] or volts[3] or 0}")].append(net)
        fitted: Mapping[str, NetPart] = {part.reference: part for part in self.parts}
        for same in nets.values():
            fed = [net for net in same if self._is_fed(net, fitted)]
            for net in same if fed else ():
                users = self.netlist.parts_on(net) & fitted.keys()
                if net not in fed and users:
                    names = in_rows(users)
                    yield (
                        "error",
                        "split-supply",
                        f"{self._called(net)} isn't connected to {self._called(fed[0])}, and "
                        f"nothing feeds it: {names}",
                    )

    def _lost_grounds(self) -> Iterator[Problem]:
        """Capacitors that meet where nothing else is. A ground was meant there."""
        fitted = {part.reference: part for part in self.parts}
        for places in self.netlist.nets.values():
            parts = [fitted.get(reference) for reference in {name for name, _pin in places}]
            if len(parts) < _FEWEST_IN_A_STAR or not all(
                part and _CAPACITOR.match(part.reference) and len(part.pins) == 2 for part in parts
            ):
                continue
            ends = {pin.net for part in parts if part for pin in part.pins}
            if not any(is_ground_net(end) or _SHIELD.search(short_name(end)) for end in ends):
                names = sorted((part.reference for part in parts if part), key=number_order)
                yield (
                    "warning",
                    "lost-ground",
                    f"{listed(names)} meet on a net that leads nowhere else, and none of them "
                    "goes to ground",
                )

    def _is_fed(self, net: str, fitted: Mapping[str, NetPart]) -> bool:
        """Whether power can come from any part on a net."""
        for reference, pin in self.netlist.nets[net]:
            part = fitted.get(reference)
            if part is None:
                continue
            if _FEEDS.match(reference) or _FEEDS_BY_SYMBOL.search(part.symbol):
                return True
            if pin.kind in _OUTPUTS or _GIVES_POWER.search(pin.name):
                return True
            if self._is_cathode(part, pin) and self._is_fed_by(part, net):
                return True
            if _RESISTOR.match(reference) and self._is_fed_through(part, net):
                return True
        return False

    def _is_fed_through(self, resistor: NetPart, net: str) -> bool:
        """Whether a resistor only connects a net, or filters what comes from a diode."""
        value = resistor.value.strip()
        if _ALMOST_NOTHING.fullmatch(value):
            return True
        return bool(_AT_MOST_100_OHMS.fullmatch(value)) and any(
            self._is_cathode(other, pin) and self._is_fed_by(other, end)
            for end in {pin.net for pin in resistor.pins} - {"", net}
            for reference, pin in self.netlist.nets[end]
            if (other := self.netlist.parts.get(reference)) is not None
        )

    def _is_fed_by(self, diode: NetPart, net: str) -> bool:
        """Whether a diode leads power to a net, and doesn't only protect a coil or a pin."""
        return any(
            is_supply_net(pin.net) or any(map(_FEEDS_A_DIODE.match, self._others(pin.net, diode)))
            for pin in diode.pins
            if pin.net not in {"", net}
        )


def check_connections(
    netlist: Netlist,
    cathodes: Mapping[str, str | None] = MappingProxyType({}),
    turned: Collection[str] = (),
    stand_ins: Collection[str] = (),
) -> Iterator[Problem]:
    """What is wrong with the connections, with the level and the code of each finding.

    ``cathodes`` has the pin at the cathode of each diode, or None if its symbol doesn't make that
    clear. For parts that aren't in there, the names of the pins decide. ``turned`` are the diodes
    that are fitted the other way round than they are drawn, so the drawing doesn't say what they
    do. ``stand_ins`` are chips on a row of pins, each of which stands for a module that somebody
    plugs in there.
    """
    return _Connections(netlist, cathodes, turned, stand_ins).check()
