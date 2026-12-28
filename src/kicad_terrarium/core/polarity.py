"""Diodes, transistors and electrolytic capacitors that are connected the wrong way round.

``DEVELOPMENT.md`` says what each rule leaves out.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterator, Mapping

from kicad_terrarium.core.data_lines import pins_on
from kicad_terrarium.core.diodes import ANODE, CATHODE
from kicad_terrarium.core.matching import Problem, in_rows, number_order, works_both_ways
from kicad_terrarium.core.net_names import is_ground_net, is_supply_net, short_name
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin
from kicad_terrarium.core.part_values import ohms

_SURELY_A_SUPPLY = re.compile(
    r"\d+V|V(CC|DD|BUS|BAT|SYS|MOT)|\+(BAT|HV|PWR|V(DC)?$|\d)", re.IGNORECASE
)
_DIODE = re.compile(r"(D|LED|CR|ZD|TVS)\d", re.IGNORECASE)
_LED = re.compile(r"(?<![A-Z])LED(?![A-Z])", re.IGNORECASE)
_ONLY_LEDS = re.compile(r"(?<![A-Z])LEDS?$", re.IGNORECASE)
_ZENER = re.compile(r"ZENER", re.IGNORECASE)
_ELECTROLYTIC = re.compile(r"C_Polarized|CP(_|$)", re.IGNORECASE)
_COIL = re.compile(r"(L|T|TR)\d")
_TEST_POINT = re.compile(r"TP\d")
_BATTERY = re.compile(r"(BT|BAT)\d")
_FUSE = re.compile(r"F\d")
_UPPER_END = re.compile(r"(D|DRAIN|C|COLLECTOR)\d?", re.IGNORECASE)
_LOWER_END = re.compile(r"(S|SOURCE|E|EMITTER)\d?", re.IGNORECASE)
_N_TYPE = re.compile(r"NMOS|NPN|(?<![A-Z])N-?(CH|FET|MOS)", re.IGNORECASE)
_P_TYPE = re.compile(r"PMOS|PNP|(?<![A-Z])P-?(CH|FET|MOS)", re.IGNORECASE)
_JFET = re.compile(r"JFET", re.IGNORECASE)
_BELOW_GROUND = re.compile(r"GND|VSS|VEE|NEG|MINUS|^-|-$", re.IGNORECASE)
_OHMS_OF_A_SHUNT = 1


def suits_other_way(kind: str, anode: str, cathode: str) -> bool:
    """Whether a diode with these nets makes more sense the other way round.

    ``kind`` has all its names. Only an LED leads to ground, and everything else away from it.
    """
    if _LED.search(kind):
        return is_ground_net(anode) or is_supply_net(cathode)
    return is_ground_net(cathode)


def _is_led(part: NetPart) -> bool:
    """Whether the symbol is an LED, or its library has nothing else."""
    library, _colon, name = part.symbol.rpartition(":")
    return bool(_LED.search(name) or _ONLY_LEDS.search(library))


def _is_shunt(value: str) -> bool:
    """Whether a resistor is as small as those that only measure a current."""
    resistance = ohms(value)
    return resistance is not None and resistance <= _OHMS_OF_A_SHUNT


class Polarity:
    """The rules for parts with a direction. See ``check_connections`` for what they get."""

    def __init__(
        self,
        netlist: Netlist,
        fitted: Mapping[str, NetPart],
        cathodes: Mapping[str, str | None],
        turned: Collection[str],
    ) -> None:
        self.netlist = netlist
        self.fitted = fitted
        self.cathodes = cathodes
        self.turned = turned

    def check(self, part: NetPart) -> Iterator[Problem]:
        """What is the wrong way round, unless the drawing of the part is it as well."""
        if part.reference in self.turned:
            return
        if len(part.pins) == 2:
            yield from self._diode(part)
            yield from self._electrolytic(part)
        else:
            yield from self._transistor(part)

    def is_cathode(self, part: NetPart, pin: Pin) -> bool:
        """Whether a pin is the cathode, going by the drawing if that is known."""
        if part.reference in self.cathodes:
            return pin.number == self.cathodes[part.reference]
        return pin.name.upper() in CATHODE

    def _is_anode(self, part: NetPart, pin: Pin) -> bool:
        if part.reference in self.cathodes:
            return self.cathodes[part.reference] not in {None, pin.number}
        return pin.name.upper() in ANODE

    def _diode(self, part: NetPart) -> Iterator[Problem]:
        names = {pin.name.upper() for pin in part.pins}
        if not names & (ANODE | CATHODE) and not _DIODE.match(part.reference):
            return
        anode, cathode = self._ends(part)
        if not anode or not cathode:
            return
        name = part.symbol.rpartition(":")[2]
        if _is_led(part):
            yield from self._led(part, anode, cathode)
        elif _LED.search(part.symbol):
            return
        elif is_supply_net(anode) and not any(map(works_both_ways, (part.value, name))):
            yield from self._shorted(part, anode, cathode)

    def _ends(self, part: NetPart) -> tuple[str, str]:
        """The nets of the anode and the cathode. A name is empty if it isn't clear which it is."""
        anode = next((pin.net for pin in part.pins if self._is_anode(part, pin)), "")
        return anode, next((pin.net for pin in part.pins if self.is_cathode(part, pin)), "")

    def _led(self, part: NetPart, anode: str, cathode: str) -> Iterator[Problem]:
        """An LED that nothing can light. A coil at its anode can, with more than the supply.

        One that sits between the ends of a battery shows that somebody put it in the wrong way.
        And two LEDs that go both ways limit a signal, such as in a guitar pedal.
        """
        supply = next(filter(is_supply_net, self._leads_to(cathode, part)), None)
        if supply is None:
            return
        where = "the anode leads to ground and the cathode to the supply"
        what = f"{where}, so nothing lights up"
        below = self._leads_to(anode, part)
        others = {name for net in below for name in self.netlist.others(net, part)}
        givers = {name for name in others if self._gives_power(self.netlist.parts[name])}
        if any(map(is_ground_net, below)) and self._has_a_light_the_other_way(part, supply):
            yield "question", "reversed-part", f"{where}. Is it a light for a reversed supply?"
        elif any(map(is_ground_net, below)):
            yield "error", "reversed-part", what
        elif any(map(is_supply_net, below)) or self._can_be_meant(part, givers):
            return
        elif any(self._switch(net, part, self._is_low) for net in below):
            yield "error", "reversed-part", what
        elif givers:
            what = f"the cathode leads to {self.netlist.called(supply)}, and the anode only to "
            what += f"{in_rows(givers)}. Is it the wrong way round?"
            yield "question", "reversed-part", what

    def _has_a_light_the_other_way(self, part: NetPart, supply: str) -> bool:
        """Whether another LED between the same rails is the right way round.

        That one shows a good supply then, and this one a supply that somebody has reversed.
        """
        for other in self.fitted.values():
            if other is part or len(other.pins) != 2 or not _is_led(other):
                continue
            anode, cathode = self._ends(other)
            if supply in self._leads_to(anode, other) and self._is_low(cathode, other):
                return True
        return False

    def _can_be_meant(self, part: NetPart, givers: Collection[str]) -> bool:
        """Whether a coil, a battery, a fuse or a diode the other way explains an LED."""
        nets = {pin.net for pin in part.pins}
        return any(
            _COIL.match(name)
            or _BATTERY.match(name)
            or _FUSE.match(name)
            or (_DIODE.match(name) and {pin.net for pin in self.netlist.parts[name].pins} == nets)
            for name in givers
        )

    def _gives_power(self, part: NetPart) -> bool:
        is_idle = part.is_resistor or part.is_capacitor
        return not is_idle and not _TEST_POINT.match(part.reference)

    def _leads_to(self, net: str, part: NetPart) -> list[str]:
        """A net and what its resistors lead to, or only the net if it's a supply or a ground."""
        is_rail = is_supply_net(net) or is_ground_net(net)
        return [net] if is_rail else [*self.netlist.behind(net, part)]

    def _switch(
        self, net: str, part: NetPart, is_low: Callable[[str, NetPart], bool]
    ) -> str | None:
        """The transistor that can lead a net to ground, going by the names of its pins."""
        near = (self.netlist.others(net, part) & self.fitted.keys()).difference(self.turned)
        for name in sorted(near, key=number_order):
            other = self.fitted[name]
            upper = {pin.net for pin in other.pins if _UPPER_END.fullmatch(pin.name)}
            lower = {pin.net for pin in other.pins if _LOWER_END.fullmatch(pin.name)}
            if net in upper and lower and all(is_low(end, other) for end in lower):
                return name
        return None

    def _is_low(self, net: str, part: NetPart) -> bool:
        """Whether a net is a ground, or leads to one through a resistor."""
        return any(map(is_ground_net, self._leads_to(net, part)))

    def _is_at_ground(self, net: str, part: NetPart) -> bool:
        """The same, if the resistor is only there to measure a current. Others prevent a short."""
        near = [self.netlist.parts[name] for name in self.netlist.others(net, part)]
        shunts = [other for other in near if other.is_resistor and _is_shunt(other.value)]
        ends = [net, *(pin.net for shunt in shunts for pin in shunt.pins)]
        return any(map(is_ground_net, ends))

    def _shorted(self, part: NetPart, anode: str, cathode: str) -> Iterator[Problem]:
        """A diode from a supply to ground, or to a transistor that switches to ground.

        One that leads to another supply feeds it. A Zener diode can protect the gate of a
        transistor whose output is the supply, and that is off when the other one is on.
        """
        kind = f"{part.symbol} {part.value} {part.description}"
        what = f"the anode is on {self.netlist.called(anode)} and the cathode on "
        if is_ground_net(cathode):
            is_signal = not _SURELY_A_SUPPLY.search(short_name(anode))
            if not is_signal or not self._has_twin_the_other_way(part, anode, cathode):
                what += f"{self.netlist.called(cathode)}, which shorts the supply"
                yield "error", "reversed-part", what
        elif is_supply_net(cathode) or _ZENER.search(kind):
            return
        elif name := self._switch(cathode, part, self._is_at_ground):
            what += f"{name}, which shorts the supply when it switches on"
            yield "error", "reversed-part", what

    def _has_twin_the_other_way(self, part: NetPart, anode: str, cathode: str) -> bool:
        """Whether another diode of the same kind goes back. Two like that limit a signal.

        That only makes sense on a signal, which can be called +IN or VIN like a supply.
        """
        for reference in self.netlist.others(anode, part) & self.netlist.others(cathode, part):
            twin = self.netlist.parts[reference]
            back = [pin.net for pin in twin.pins if self._is_anode(twin, pin)]
            if twin.value == part.value and len(twin.pins) == 2 and back == [cathode]:
                return True
        return False

    def _electrolytic(self, part: NetPart) -> Iterator[Problem]:
        if not _ELECTROLYTIC.search(part.symbol.partition(":")[2]):
            return
        ends = {pin.name if pin.name in {"+", "-"} else pin.number: pin.net for pin in part.pins}
        plus, minus = ends.get("+") or ends.get("1", ""), ends.get("-") or ends.get("2", "")
        if is_ground_net(plus) and is_supply_net(minus):
            what = f"the plus side is on {self.netlist.called(plus)} and the minus side on "
            yield "error", "reversed-part", f"{what}{self.netlist.called(minus)}"

    def _transistor(self, part: NetPart) -> Iterator[Problem]:
        """One of the N type whose ends for the load and for ground are exchanged.

        Something has to pull its other end up to a supply. Without that, it can also be a switch
        for a signal. If that end is the minus of a battery, it is a switch in the way back there.
        """
        kind = f"{part.symbol} {part.value} {part.description}"
        upper = [pin for pin in part.pins if _UPPER_END.fullmatch(pin.name)]
        lower = [pin for pin in part.pins if _LOWER_END.fullmatch(pin.name)]
        nets = {pin.net for pin in lower}
        is_n_type = _N_TYPE.search(kind) and not _P_TYPE.search(kind) and not _JFET.search(kind)
        if not is_n_type or not upper or len(nets) != 1:
            return
        [net] = nets
        is_turned = all(is_ground_net(pin.net) for pin in upper) and not is_ground_net(net)
        is_minus = _BELOW_GROUND.search(short_name(net)) is not None
        if not is_turned or is_minus or not self._is_pulled_up(net, part):
            return
        what = pins_on(self.netlist, [*upper, *lower])
        if any(pin.name.upper().startswith("D") for pin in upper):
            what += ", so it always conducts through the diode inside it"
            yield "error", "reversed-part", what
        else:
            yield "question", "reversed-part", f"{what}. Is it the wrong way round?"

    def _is_pulled_up(self, net: str, part: NetPart) -> bool:
        """Whether a resistor or a diode leads from a net to a supply."""
        for reference in self.netlist.others(net, part) & self.fitted.keys():
            other = self.fitted[reference]
            up = [pin for pin in other.pins if is_supply_net(pin.net)]
            is_diode = len(other.pins) == 2 and any(self.is_cathode(other, pin) for pin in up)
            if up and (other.is_resistor or is_diode):
                return True
        return False
