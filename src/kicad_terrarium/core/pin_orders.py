"""Pins that are numbered for another package.

A transistor has its three legs in another order in SOT-23 than in TO-92, and a crystal with four
pads has its ends on opposite corners. KiCad draws and connects either symbol on either footprint.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping

LEGS = {"bipolar transistors": frozenset("BCE"), "MOSFETs": frozenset("DGS")}
_ENDS = {"bipolar transistors": "E", "MOSFETs": "S"}
_WORDS = re.compile("BASE|COLLECTOR|EMITTER|GATE|DRAIN|SOURCE")
ORDERS: dict[str, dict[str, tuple[str, ...]]] = {
    "bipolar transistors": {
        "SOT-23": ("BEC",),
        "SOT-323": ("BEC",),
        "SOT-89": ("BCE",),
        "SOT-223": ("BCE",),
        "TO-247": ("BCE",),
    },
    "MOSFETs": {
        "SOT-23": ("GSD", "DSG", "SDG"),
        "SOT-323": ("GSD",),
        "SOT-223": ("GDS",),
        "TO-220": ("GDS",),
        "TO-247": ("GDS",),
        "TO-252": ("GDS",),
        "TO-263": ("GDS",),
    },
}
_KIND = re.compile(
    r"(?<![A-Z])(NPN|PNP|[NP]MOS)(_Darlington|_BRT|_Depletion)?(?![A-Z])", re.IGNORECASE
)
_P_CHANNEL = re.compile(r"(?<![A-Z\d])P[ -]?(CH|MOS)", re.IGNORECASE)
_PACKAGE = re.compile(r"(SOT|TO)-(\d+)(?!-[4-9]|\d)")
_CRYSTAL = re.compile(r"Crystal_SMD_.*-4Pin", re.IGNORECASE)


def _in_order(letters: str) -> str:
    return ", ".join(letters)


def _legs(pins: Mapping[str, str]) -> str:
    """What is on pins 1, 2 and 3 of a transistor, one letter for each leg."""
    names = [pins.get(number, "").strip("~{} ").upper() for number in "123"]
    return "".join(name[0] if _WORDS.fullmatch(name) else name for name in names)


def _transistor(pins: Mapping[str, str], package: str) -> str | None:
    legs, found = _legs(pins), _PACKAGE.match(package)
    if found is None or len(legs) != len("123") or not pins.keys() <= set("1234"):
        return None
    for kind, letters in LEGS.items():
        right = ORDERS[kind].get(found[0], ())
        if letters == set(legs) and right and legs not in right:
            return (
                f"has {_in_order(legs)} on pins 1, 2 and 3, but {kind} in {found[0]} have "
                f"{_in_order(right[0])} there"
            )
    return None


def fitting_symbol(symbol: str, package: str, *, has_tab: bool = False) -> str | None:
    """What KiCad calls its general symbol of the same kind with the right order for a package.

    With ``has_tab``, the footprint has a pad 4. It is the same as the leg in the middle.
    """
    kind, found = _KIND.search(symbol), _PACKAGE.match(package)
    if kind is None or found is None:
        return None
    legs = "MOSFETs" if kind[1].upper().endswith("MOS") else "bipolar transistors"
    orders = ORDERS[legs].get(found[0])
    order = orders[0] + (orders[0][1] if has_tab else "") if orders else ""
    return f"Q_{kind[1].upper()}{kind[2] or ''}_{order}" if order else None


def wrong_order(pins: Mapping[str, str], package: str) -> str | None:
    """What is wrong with a symbol's numbers on one of KiCad's footprints, or None.

    ``pins`` has the name of each pin by its number.
    """
    if _CRYSTAL.match(package) and pins.keys() == {"1", "2"}:
        return "has pins 1 and 2, but a crystal with four pads has its other end on pad 3, not on 2"
    return _transistor(pins, package)


def is_wired_to_fit(
    kind: str, pins: Mapping[str, str], package: str, low: Collection[str], high: Collection[str]
) -> bool:
    """Whether a transistor with the wrong order has wires for the right one.

    Then only the names in the drawing are wrong. The emitter or source is nearly always the end
    at ground, or for a PNP the end at the supply. ``low`` and ``high`` are the pins that are there,
    and ``kind`` is what the part is called. A P-channel transistor can have either end at a
    supply: the source as a switch, and the drain where it protects against a reversed battery.
    """
    legs, found, named = _legs(pins), _PACKAGE.match(package), _KIND.search(kind)
    if found is None or _P_CHANNEL.search(kind):
        return False
    ends = high if named is not None and named[1].upper() == "PNP" else low
    return any(
        str(order.index(end) + 1) in ends and str(legs.index(end) + 1) not in ends
        for family, end in _ENDS.items()
        if LEGS[family] == set(legs)
        for order in ORDERS[family].get(found[0], ())[:1]
    )
