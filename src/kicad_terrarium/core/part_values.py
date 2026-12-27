"""What the value of a part says, as people write it."""

from __future__ import annotations

import re

_TIMES = {"R": 1, "K": 1_000, "M": 1_000_000}
_PARTS_OF_A_FARAD = {"P": 1e-12, "N": 1e-9, "U": 1e-6}
_RESISTANCE = re.compile(
    r"(\d+)(?:[.,](\d+))?\s*(?:([KMR])(\d*)(?:\s*(?:OHMS?|\u03a9|\u2126))?|OHMS?|\u03a9|\u2126)(?!\w)",
    re.IGNORECASE,
)
_CAPACITANCE = re.compile(
    r"(\d+)(?:[.,](\d+))?\s*([PNU\u00b5\u03bc])(\d*)\s*F?(?![A-Z0-9])", re.IGNORECASE
)


def ohms(value: str) -> float | None:
    """The resistance in 5.1k, 5k1, 5,1 kOhm or 10R, or None if a value isn't that clear.

    A bare number is none: 512 can be 512 ohms, or the mark on a resistor with 5.1k.
    """
    found = _RESISTANCE.match(value.strip())
    if found is None or (found[2] and found[4]):
        return None
    return float(f"{found[1]}.{found[2] or found[4] or 0}") * _TIMES[(found[3] or "R").upper()]


def farads(value: str) -> float | None:
    """The capacitance in 22p, 4n7, 0,1 uF or 100nF/50V, or None if a value isn't that clear."""
    found = _CAPACITANCE.match(value.strip())
    if found is None or (found[2] and found[4]):
        return None
    number = float(f"{found[1]}.{found[2] or found[4] or 0}")
    return number * _PARTS_OF_A_FARAD.get(found[3].upper(), 1e-6)
