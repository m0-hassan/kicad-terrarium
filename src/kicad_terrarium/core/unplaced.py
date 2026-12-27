"""Parts that have no footprint and aren't on the board: forgotten there, or meant to be beside it.

Only the board can tell. A net that joins nothing but parts on the board, with no plug, test point
or bare pad to solder a wire to, has to be there completely.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping

from kicad_terrarium.core.footprints import pad_names
from kicad_terrarium.core.net_names import short_name
from kicad_terrarium.core.netlist import Netlist
from kicad_terrarium.core.pads import pad_nets
from kicad_terrarium.core.sexpr import Node

_ADDED_ON_THE_BOARD = "REF**"
_FEWEST_TO_CONNECT = 2
_TAKES_A_WIRE = re.compile(
    r"(J|P|X|CN|CONN?|USB|TP|H|MH|W|E|K|SW|S|M|MOT|LS|SPK?|MK|MIC|BT|BAT|TC)\d*\??", re.IGNORECASE
)


def is_laid_out(there: int, parts: int) -> bool:
    """Whether a board is made from a design and well under way, so that a part can be missing."""
    return there > 0 and 2 * there >= parts


def nets_for_wires(
    text: str, placed: Mapping[tuple[str, str], list[Node]], known: Collection[str]
) -> set[str]:
    """The nets of plugs and wire pads that are only on the board, which ``text`` is the file of."""
    found: set[str] = set()
    for (reference, _name), copies in placed.items():
        is_loose = reference == _ADDED_ON_THE_BOARD or _TAKES_A_WIRE.fullmatch(reference)
        if is_loose and reference not in known:
            names = {name for copy in copies for name in pad_names(copy)}
            found.update(*pad_nets(text, copies, names).values())
    return {short_name(net) for net in found}


def is_missing(
    reference: str, netlist: Netlist, there: Collection[str], for_wires: Collection[str]
) -> bool:
    """Whether parts on the board need this one, and no wire can lead to it.

    A part on a single net, such as a test point, connects nothing.
    """
    part = netlist.parts.get(reference)
    nets = {pin.net for pin in part.pins} - {""} if part is not None else set()
    if len(nets) < _FEWEST_TO_CONNECT or reference in netlist.doubled:
        return False
    for net in nets:
        others = netlist.parts_on(net) - {reference}
        if others.intersection(there) and short_name(net) not in for_wires:
            if not any(map(_TAKES_A_WIRE.fullmatch, others)):
                return True
    return False
