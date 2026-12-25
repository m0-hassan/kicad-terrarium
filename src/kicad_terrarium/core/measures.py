"""Read the numbers in the forms of KiCad's files."""

from __future__ import annotations

import math
import re

from kicad_terrarium.core.sexpr import Node, SExprError

NUMBER = re.compile(r"-?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")
_KEYWORDS = frozenset({"oval", "unlocked"})


def numbers(form: Node | None, count: int) -> list[float]:
    """The first numbers in a form, with zeros for those that aren't there.

    The size of a hole can start with ``oval``, and the place of a text can end with
    ``unlocked``. These words don't count.
    """
    if form is None:
        return [0.0] * count
    words = [word.text for word in form.words if word.text not in _KEYWORDS][:count]
    try:
        values = [float(word) for word in words]
    except ValueError:
        values = [math.nan]
    if not all(map(math.isfinite, values)):
        raise SExprError(f"({form.head} ...) has something other than numbers")
    return values + [0.0] * (count - len(values))
