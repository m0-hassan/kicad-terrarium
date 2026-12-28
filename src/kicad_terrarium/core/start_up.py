"""Processors that never start their program.

A crystal needs small capacitors, and some pins need the right level at that moment. The makers
say so in their datasheets, see ``DEVELOPMENT.md``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping

from kicad_terrarium.core.matching import Problem, listed, number_order
from kicad_terrarium.core.net_names import is_ground_net, is_supply_net
from kicad_terrarium.core.netlist import Netlist, NetPart, Pin
from kicad_terrarium.core.part_values import farads

_CRYSTAL = re.compile(r"CRYSTAL|XTAL|RESONATOR", re.IGNORECASE)
_NO_CRYSTAL = re.compile(r"OSC|SPEAKER|BUZZER", re.IGNORECASE)
_FAR_TOO_MUCH = 1e-9
_ESP32 = re.compile(r"ESP32(-[A-Z]\d+)?-(WROOM|WROVER|MINI|SOLO|PICO)", re.IGNORECASE)
_BOARD = re.compile(r"DEV|KIT|BOARD", re.IGNORECASE)
_PINS_OF_A_BOARD = frozenset({"5V", "VBUS", "VUSB", "VIN"})
_LOADS_IF_LOW = {
    **dict.fromkeys(("", "-S2", "-S3"), "0"),
    **dict.fromkeys(("-C2", "-C3", "-C6", "-H2"), "9"),
}
_STM32 = re.compile(r"STM32(F[0-4]|L[01])", re.IGNORECASE)
_SUPPLY = re.compile(r"\+?3V3|\+?3\.3V|V(CC|DD)\w*", re.IGNORECASE)
_PLUG = re.compile(r"(J|P|X|CN|CON|USB)\d", re.IGNORECASE)
_TEST_POINT = re.compile(r"TP\d")
_BUTTON = re.compile(r"SW_PUSH|BUTTON|TACT", re.IGNORECASE)


class StartUp:
    """The rules for what a processor needs to start."""

    def __init__(self, netlist: Netlist, fitted: Mapping[str, NetPart]) -> None:
        self.netlist = netlist
        self.fitted = fitted

    def check(self, part: NetPart) -> Iterator[Problem]:
        yield from self._crystal(part)
        name = f"{part.symbol.partition(':')[2]} {part.value}"
        pins = {
            word: pin for pin in part.pins for word in re.split(r"[^A-Z0-9_]+", pin.name.upper())
        }
        is_board = _BOARD.search(name) is not None or not _PINS_OF_A_BOARD.isdisjoint(pins)
        if (module := _ESP32.search(name)) and not is_board and self._has_power(part):
            number = _LOADS_IF_LOW.get((module[1] or "").upper())
            yield from self._enable(part, pins.get("EN") or pins.get("CHIP_PU"))
            yield from self._load(part, pins.get(f"IO{number}") or pins.get(f"GPIO{number}"))
        elif _STM32.search(name) and self._is_held(part, pins.get("BOOT0"), is_supply_net):
            what = "BOOT0 leads to the supply, so the chip never starts the program in its flash"
            yield "error", "start-pin", what

    def _crystal(self, part: NetPart) -> Iterator[Problem]:
        """A crystal with a capacitor at both of its pins that is a hundred times too large."""
        name = part.symbol.partition(":")[2]
        if not _CRYSTAL.search(name) or _NO_CRYSTAL.search(name):
            return
        nets = {pin.net for pin in part.pins} - {""}
        signals = [net for net in nets if not is_ground_net(net) and not is_supply_net(net)]
        large = [
            [
                self.fitted[name]
                for name in self.netlist.others(net, part) & self.fitted.keys()
                if self._is_far_too_large(self.fitted[name])
            ]
            for net in signals
        ]
        if len(signals) == 2 and all(large):
            both = sorted((one for some in large for one in some), key=_order)
            what = listed([f"{one.reference} ({one.value.strip()})" for one in both])
            what += " are far too large. A crystal needs some picofarads there, or it won't start"
            yield "error", "crystal-capacitors", what

    def _is_far_too_large(self, part: NetPart) -> bool:
        """Whether a part is a capacitor to ground with a nanofarad or more."""
        return (
            part.is_capacitor
            and any(is_ground_net(pin.net) for pin in part.pins)
            and (farads(part.value) or 0) >= _FAR_TOO_MUCH
        )

    def _has_power(self, part: NetPart) -> bool:
        """Whether somebody has begun to connect a module. Nobody misses a pin before that."""
        nets = _supplies(part)
        return any(self.netlist.others(net, part) and not is_ground_net(net) for net in nets)

    def _enable(self, part: NetPart, pin: Pin | None) -> Iterator[Problem]:
        """The pin that switches the module on. Espressif says that it mustn't be left open."""
        if pin is None or pin.net in _supplies(part):
            return
        if not self._leads_only_to(part, pin, is_ground_net):
            return
        if not self._is_held(part, pin, is_ground_net):
            what = f"nothing pulls {pin.name} up, so it's left to chance whether the module "
            yield "error", "start-pin", f"{what}starts. It needs about 10k to 3.3V"
        elif not self._is_pressed_up(part, pin):
            yield "error", "start-pin", f"{pin.name} leads to ground, so the module stays off"

    def _is_pressed_up(self, part: NetPart, pin: Pin) -> bool:
        """Whether a button leads a pin to a supply, so that a module runs while it is pressed."""
        near = () if is_ground_net(pin.net) else self.netlist.others(pin.net, part)
        buttons = [
            other for other in map(self.netlist.parts.__getitem__, near) if _is_button(other)
        ]
        return any(is_supply_net(end.net) for button in buttons for end in button.pins)

    def _load(self, part: NetPart, pin: Pin | None) -> Iterator[Problem]:
        """The pin that asks for a new program when it's low at the start."""
        if pin is not None and self._is_held(part, pin, is_ground_net):
            what = f"{pin.name} leads to ground, so the module waits for a new program at each "
            yield "error", "start-pin", f"{what}start"

    def _is_held(self, part: NetPart, pin: Pin | None, is_there: Callable[[str], bool]) -> bool:
        """Whether a wire or a resistor keeps a pin at one level, and nothing can change that."""
        if pin is None or not pin.net or not self._leads_only_to(part, pin, is_there):
            return False
        others = self.netlist.others(pin.net, part) & self.fitted.keys()
        return is_there(pin.net) or any(
            is_there(end.net)
            for name in others
            if self.fitted[name].is_resistor
            for end in self.fitted[name].pins
        )

    def _leads_only_to(self, part: NetPart, pin: Pin, is_there: Callable[[str], bool]) -> bool:
        """Whether nothing at a pin leads anywhere else at the start.

        A capacitor doesn't hold a level, and nobody presses a button then.
        """
        if is_there(pin.net):
            return True
        if is_supply_net(pin.net) or is_ground_net(pin.net):
            return False
        if f"{part.reference}.{pin.number}" in self.netlist.lost:
            return False
        for name in self.netlist.others(pin.net, part) if pin.net else ():
            other = self.netlist.parts[name]
            is_idle = other.is_capacitor or _TEST_POINT.match(name) is not None
            if is_idle or _is_button(other) or not other.fitted:
                continue
            if _PLUG.match(name) or other.symbol.startswith("Connector"):
                return False
            if not all(end.net in {"", pin.net} or is_there(end.net) for end in other.pins):
                return False
        return True


def _supplies(part: NetPart) -> set[str]:
    """The nets that a module gets its power from, whatever they are called."""
    return {pin.net for pin in part.pins if _SUPPLY.fullmatch(pin.only_name)} - {""}


def _is_button(part: NetPart) -> bool:
    return len(part.pins) == 2 and _BUTTON.search(part.symbol) is not None


def _order(part: NetPart) -> tuple[object, ...]:
    return tuple(number_order(part.reference))
