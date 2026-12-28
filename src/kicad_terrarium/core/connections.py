"""Connections that are wrong on nearly every board, and that KiCad's rule check lets pass.

KiCad only knows which kinds of pins may meet. The names of pins and nets say more: a pin
called GND doesn't belong on +5V. Each rule here comes from mistakes that people described
when they corrected a published board. ``DEVELOPMENT.md`` says what each one leaves out.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterator, Mapping
from types import MappingProxyType

from kicad_terrarium.core.data_lines import DataLines, Functions, pins_on
from kicad_terrarium.core.matching import (
    Problem,
    in_rows,
    listed,
    number_order,
    shortened,
)
from kicad_terrarium.core.net_names import (
    is_ground_net,
    is_negative_net,
    is_supply_net,
    short_name,
)
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin
from kicad_terrarium.core.part_values import ohms
from kicad_terrarium.core.pin_names import is_ground, is_thermal_pad
from kicad_terrarium.core.polarity import Polarity
from kicad_terrarium.core.start_up import StartUp

_GROUND_PIN = re.compile(r"[ADPS]?GND[AD]?\d*", re.IGNORECASE)
_LOWEST_PIN = re.compile(r"VSS[AD]?\d*", re.IGNORECASE)
_SUPPLY_PIN = re.compile(r"[AD]?V(CC|DD)(A|IO|\d)*|VCCIO|VDDIO|V\+", re.IGNORECASE)
_NEGATIVE_PIN = re.compile(r"V-|VEE|-V.*|VNEG", re.IGNORECASE)
_A_PLUG = re.compile(r"(J|P|X|CN|CON|USB)\d", re.IGNORECASE)
_FEWEST_ON_A_JOINED_NET = 3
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


def _grounds(part: NetPart) -> list[Pin]:
    """VSS is ground, except for a chip that has a GND as well: there it can be a supply."""
    grounds = [pin for pin in part.pins if _GROUND_PIN.fullmatch(pin.only_name)]
    return grounds or [pin for pin in part.pins if _LOWEST_PIN.fullmatch(pin.only_name)]


def _has_a_ground(part: NetPart) -> bool:
    """Whether a part has a pin for ground, going by the names. That can be its thermal pad."""
    return any(
        (is_ground(pin.name) and not _NEGATIVE_PIN.fullmatch(pin.only_name))
        or is_ground_net(pin.name)
        or (is_thermal_pad(pin.name) and is_ground_net(pin.net))
        for pin in part.pins
    )


def _below_ground(part: NetPart) -> list[Pin]:
    """The pins at the lower end of a chip that can have ground, or a supply, at its upper one.

    An op-amp or an ECL chip can, but not with a pin for ground, and a supply above ground doesn't
    belong at the lower end. Early chips such as the 4004 have VDD there and VSS above.
    """
    supplies = [pin for pin in part.pins if _SUPPLY_PIN.fullmatch(pin.only_name)]
    if supplies and all(is_negative_net(pin.net) for pin in supplies):
        return supplies
    lower = [pin for pin in part.pins if pin.net and _NEGATIVE_PIN.fullmatch(pin.only_name)]
    can_be = not any(is_ground_net(pin.net) or is_supply_net(pin.net) for pin in lower)
    return lower if can_be and not _has_a_ground(part) else []


def _lives_off_its_data(part: NetPart) -> bool:
    """Whether a sensor gets its power from its only wire, DQ. Then its supply pin is on ground."""
    names = {pin.only_name.upper() for pin in part.pins}
    return "DQ" in names and len({pin.net for pin in part.pins} - {""}) == 2


def _doubles_a_voltage(part: NetPart) -> bool:
    """Whether a charge pump is turned round. Then its ground pin takes the supply."""
    nets = {pin.only_name.upper(): pin.net for pin in part.pins}
    outputs = [nets.get(name, "") for name in ("OUT", "VOUT")]
    return {"CAP+", "CAP-"} <= nets.keys() and any(map(is_ground_net, outputs))


def _names_of(parts: list[NetPart]) -> str:
    """Q1 (BC847), or Q1 and Q2 (BC847) if both have the same value."""
    [value, *others] = {part.value.strip("~ ") for part in parts}
    names = in_rows(part.reference for part in parts)
    return f"{names} ({value})" if value and not others else names


def _leads_to_ground(part: NetPart) -> bool:
    return any(is_ground_net(pin.net) for pin in part.pins)


class _Connections:
    def __init__(
        self,
        netlist: Netlist,
        cathodes: Mapping[str, str | None],
        turned: Collection[str],
        stand_ins: Collection[str],
        functions: Functions,
    ) -> None:
        self.netlist = netlist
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
        fitted = {part.reference: part for part in self.parts}
        self.lines = DataLines(netlist, functions)
        self.polarity = Polarity(netlist, fitted, cathodes, turned)
        self.start_up = StartUp(netlist, fitted)
        self.joined = self._find_joined_supplies()

    def check(self) -> Iterator[Problem]:
        """What is wrong with each part, said once for parts with the same mistake."""
        found: dict[Problem, list[NetPart]] = defaultdict(list)
        for part in self.parts:
            rules: tuple[Callable[[NetPart], Iterator[Problem]], ...] = (self._bridged,)
            if len(part.pins) != 2:
                rules = (self._supply, self.lines.check, self._usb_c)
            for rule in (self._doubled, *rules, self.polarity.check, self.start_up.check):
                for problem in rule(part):
                    found[problem].append(part)
        for (level, code, message), parts in found.items():
            yield level, code, f"{_names_of(parts)}: {message}"
        yield from self._joined_supplies()
        yield from self._split_supplies()
        yield from self._lost_grounds()

    def _supply(self, part: NetPart) -> Iterator[Problem]:
        """A pin for ground on a supply, or the other way round."""
        high = [
            pin for pin in _grounds(part) if pin.net not in self.joined and is_supply_net(pin.net)
        ]
        supplies = [pin for pin in part.pins if _SUPPLY_PIN.fullmatch(pin.only_name)]
        low = [pin for pin in supplies if is_ground_net(pin.net)]
        is_exchanged = bool(high and low)
        if not is_exchanged:
            high = [] if _doubles_a_voltage(part) else high
            low = [] if _lives_off_its_data(part) else low
        if not high and not low:
            return
        wrong = [*high, *low, *_below_ground(part)]
        what = pins_on(self.netlist, sorted(wrong, key=part.pins.index))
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
        supplies = [pin for pin in part.pins if _SUPPLY_PIN.fullmatch(pin.only_name)]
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
                f"{names} have their pins for ground on {self.netlist.called(net)}, so ground and "
                "this supply are one net",
            )

    def _doubled(self, part: NetPart) -> Iterator[Problem]:
        """A number that two pins of a symbol share, although they lead to different nets.

        The mistake is in the symbol, so the message names no net. Then its parts share one. If a
        hidden pin is the only one on its net, KiCad may have given the pad the other net.
        """
        nets: dict[str, dict[str, Pin]] = defaultdict(dict)
        for pin in part.pins if part.footprint else ():
            if pin.number and pin.net:
                nets[pin.number].setdefault(pin.net, pin)
        for number, pins in nets.items():
            if len(pins) > 1:
                often = "twice" if len(pins) == 2 else f"{len(pins)} times"
                names = dict.fromkeys(pin.name for pin in pins.values() if pin.name.strip("~"))
                called = f", as {listed([*names])}," if len(names) > 1 else ""
                what = f"the symbol has pin {number} {often}{called} on different nets"
                used = [net for net in pins if self.netlist.others(net, part)]
                if len(used) == 1:
                    what += ", and only one of them leads anywhere. Is the pad on that one?"
                    yield "question", "doubled-pin", what
                elif used:
                    yield "error", "doubled-pin", f"{what}. A pad has only one net"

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
        if is_plug or is_other or not power or not self.netlist.others(power, part):
            return
        lost = {f"{part.reference}.{pins[name].number}" for name in ("CC1", "CC2")}
        if not lost.isdisjoint(self.netlist.lost):
            return
        first, second = pins["CC1"].net, pins["CC2"].net
        idle = [
            name
            for name, net in (("CC1", first), ("CC2", second))
            if not net or not self.netlist.others(net, part)
        ]
        if len(idle) == 2:
            what = "CC1 and CC2 lead nowhere, so a USB-C charger gives no power. "
            what += "A device needs 5.1k to ground on each"
        elif first == second:
            if not any(map(_leads_to_ground, self._resistors_on(first, part))):
                return
            what = "CC1 and CC2 are on one net, so some cables give no power. "
            what += "Each needs 5.1k of its own to ground"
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
        resistors = self._resistors_on(net, socket)
        if len(resistors) != 1 or any(map(_CONTROLS.match, self.netlist.others(net, socket))):
            return ""
        [resistor] = resistors
        value = ohms(resistor.value) if resistor in self.parts else None
        is_odd = value and abs(value - _OF_A_USB_DEVICE) > _AT_MOST_OFF * _OF_A_USB_DEVICE
        return resistor.value.strip() if is_odd and _leads_to_ground(resistor) else ""

    def _resistors_on(self, net: str, part: NetPart) -> list[NetPart]:
        others = (self.netlist.parts[name] for name in self.netlist.others(net, part))
        return [other for other in others if other.is_resistor]

    def _bridged(self, part: NetPart) -> Iterator[Problem]:
        """A part that does nothing. A resistor of 0 ohms has the same net on both ends often."""
        first, second = part.pins
        if part.is_resistor and _NOTHING.match(part.value.strip()):
            return
        if first.net and first.net == second.net and _TWO_ENDS.match(part.reference):
            on = self.netlist.called(first.net)
            yield "warning", "bridged-part", f"both ends are on {on}, which has no effect"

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
                        f"{self.netlist.called(net)} isn't connected to "
                        f"{self.netlist.called(fed[0])}, and nothing feeds it: {names}",
                    )

    def _lost_grounds(self) -> Iterator[Problem]:
        """Capacitors that meet where nothing else is. A ground was meant there."""
        fitted = {part.reference: part for part in self.parts}
        for places in self.netlist.nets.values():
            parts = [fitted.get(reference) for reference in {name for name, _pin in places}]
            if len(parts) < _FEWEST_IN_A_STAR or not all(
                part and part.is_capacitor for part in parts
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
            if self.polarity.is_cathode(part, pin) and self._is_fed_by(part, net):
                return True
            if part.is_resistor and self._is_fed_through(part, net):
                return True
        return False

    def _is_fed_through(self, resistor: NetPart, net: str) -> bool:
        """Whether a resistor only connects a net, or filters what comes from a diode."""
        value = resistor.value.strip()
        if _ALMOST_NOTHING.fullmatch(value):
            return True
        return bool(_AT_MOST_100_OHMS.fullmatch(value)) and any(
            self.polarity.is_cathode(other, pin) and self._is_fed_by(other, end)
            for end in {pin.net for pin in resistor.pins} - {"", net}
            for reference, pin in self.netlist.nets[end]
            if (other := self.netlist.parts.get(reference)) is not None
        )

    def _is_fed_by(self, diode: NetPart, net: str) -> bool:
        """Whether a diode leads power to a net, and doesn't only protect a coil or a pin."""
        return any(
            is_supply_net(pin.net)
            or any(map(_FEEDS_A_DIODE.match, self.netlist.others(pin.net, diode)))
            for pin in diode.pins
            if pin.net not in {"", net}
        )


def check_connections(
    netlist: Netlist,
    cathodes: Mapping[str, str | None] = MappingProxyType({}),
    turned: Collection[str] = (),
    stand_ins: Collection[str] = (),
    functions: Functions = MappingProxyType({}),
) -> Iterator[Problem]:
    """What is wrong with the connections, with the level and the code of each finding.

    ``cathodes`` has the pin at the cathode of each diode, or None if its symbol doesn't make that
    clear. For parts that aren't in there, the names of the pins decide. ``turned`` are the diodes
    and transistors whose legs are others than the drawing says, so it doesn't tell what they do.
    ``stand_ins`` are chips on a row of pins, each of which stands for a module that somebody
    plugs in there. ``functions`` has what else each pin of a processor can do, by the reference
    of the part and the number of the pin.
    """
    return _Connections(netlist, cathodes, turned, stand_ins, functions).check()
