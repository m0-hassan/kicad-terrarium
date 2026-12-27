"""Pins without a pad and pads without a pin, and what their numbers say."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable

_DIGITS = "0123456789"
_SHELL = re.compile(
    r"SH(IELD|ELL|LD)?\d*|CASE|CHASSIS|HOUSING|MP\d*|MOUNT(ING)?[ _]?(PIN|PAD|TAB)?\d*",
    re.IGNORECASE,
)


def _place(name: str) -> tuple[str, int]:
    """A number in two parts, such as A and 12 for A12. Without a digit it is the first."""
    letters = name.rstrip(_DIGITS)
    return letters.upper(), int(name[len(letters) :] or 0)


def is_shell(number: str, name: str) -> bool:
    """Whether a pin is the metal around a plug or only holds it, which some plugs don't have."""
    return any(_SHELL.fullmatch(word) for word in (number, name))


def pads_left_over(pins: Collection[str], pads: Iterable[str]) -> list[str]:
    """The pads that a pin without one can be meant for, because no pin has their number.

    They come after the last pad that has a pin, or are numbered in another way. One between the
    others is nearly always a contact that the symbol leaves out.
    """
    known = list(pads)
    last: dict[str, int] = {}
    for letters, count in (_place(pad) for pad in known if pad in pins):
        last[letters] = max(count, last.get(letters, count))
    return [
        pad for pad in known if pad not in pins and _place(pad)[1] > last.get(_place(pad)[0], -1)
    ]


def is_left_out(number: str, pads: Iterable[str]) -> bool:
    """Whether a pad is missing in the middle of others, and not after the last one.

    It also counts as left out if the footprint has none that is numbered in this way.
    """
    letters, count = _place(number)
    same = [place for start, place in map(_place, pads) if start == letters]
    return not same or max(same) > count


def numbers_differ(pins: Collection[str], pads: Collection[str], missing: Iterable[str]) -> bool:
    """Whether the footprint numbers its pads in another way than the symbol numbers its pins.

    Then no pin has a pad, or a pad of the same kind is left over for one that has none, and the
    other pins may be on the wrong pads, too.
    """
    if pads and not set(pins).intersection(pads):
        return True
    kinds = {_place(pin)[0] for pin in missing}
    return any(_place(pad)[0] in kinds for pad in pads_left_over(pins, pads))
