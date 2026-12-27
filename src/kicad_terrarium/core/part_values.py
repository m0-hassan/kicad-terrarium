"""What the value of a part says, as people write it."""

from __future__ import annotations

import re

_TIMES = {"R": 1, "K": 1_000, "M": 1_000_000}
_RESISTANCE = re.compile(
    r"(\d+)(?:[.,](\d+))?\s*(?:([KMR])(\d*)(?:\s*(?:OHMS?|\u03a9|\u2126))?|OHMS?|\u03a9|\u2126)(?!\w)",
    re.IGNORECASE,
)


def ohms(value: str) -> float | None:
    """The resistance in 5.1k, 5k1, 5,1 kOhm or 10R, or None if a value isn't that clear.

    A bare number is none: 512 can be 512 ohms, or the mark on a resistor with 5.1k.
    """
    found = _RESISTANCE.match(value.strip())
    if found is None or (found[2] and found[4]):
        return None
    return float(f"{found[1]}.{found[2] or found[4] or 0}") * _TIMES[(found[3] or "R").upper()]
