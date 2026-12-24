"""Whether a board still has the parts and connections of its schematic."""

from __future__ import annotations

from collections import Counter, defaultdict

from kicad_terrarium.core.footprints import board_footprints, placed_reference, read_board
from kicad_terrarium.core.matching import number_order
from kicad_terrarium.core.netlist import Netlist, PinPlace, is_unnamed, plain_name
from kicad_terrarium.core.sexpr import Node, parse


def board_differences(netlist: Netlist, board: str) -> list[str] | None:
    """Where the board isn't as the schematic is now, or None if no part is on it yet.

    Nets are compared by the pads that they join. KiCad makes up a name for every net that has
    none, and older versions made up others.
    """
    placed: dict[str, list[Node]] = {}
    for footprint in board_footprints(read_board(board)):
        placed.setdefault(placed_reference(footprint), []).append(footprint)
    if not placed.keys() & netlist.parts.keys():
        return None
    found: list[str] = []
    pads: dict[PinPlace, str] = {}
    for reference in sorted(netlist.parts, key=number_order):
        part = netlist.parts[reference]
        if not part.on_board or not part.footprint:
            continue
        copies = placed.get(reference)
        if copies is None:
            found.append(f"{reference} isn't on the board")
            continue
        names = {(copy.text() or "").rpartition(":")[2] for copy in copies}
        if (wanted := part.footprint.rpartition(":")[2]) not in names:
            found.append(f"{reference} has the footprint {min(names)} on the board, not {wanted}")
        for pad in (pad for copy in copies for pad in copy.all("pad") if pad.text()):
            net = parse(board[pad.start : pad.end], "pad", everything=True).first("net")
            name = net.words[-1].text if net is not None and net.words else ""
            place = reference, pad.text() or ""
            if not pads.get(place):
                pads[place] = "" if name.startswith("unconnected-(") else plain_name(name)
        missing = [
            number
            for number, pin in part.pins.items()
            if (reference, number) not in pads and len(netlist.nets.get(pin.net, ())) > 1
        ]
        if missing:
            numbers = ", ".join(sorted(missing, key=number_order))
            found.append(f"{reference} has no pad {numbers} on the board")
    return found + _other_nets(netlist, pads)


def _other_nets(netlist: Netlist, pads: dict[PinPlace, str]) -> list[str]:
    """Pads on another net than the rest of their schematic net, and nets that became one."""
    found = []
    joined: dict[str, list[str]] = defaultdict(list)
    for net, pins in netlist.nets.items():
        here = [pin for pin in pins if pin in pads]
        names = Counter(pads[pin] for pin in here if pads[pin])
        if len(here) < 2 and net not in names:
            continue
        twin = net if net in names else names.most_common(1)[0][0] if names else ""
        joined[twin].append(net)
        shown = f"with {'.'.join(here[0])}" if is_unnamed(net) else f"on {net}"
        for pin in here:
            if pads[pin] != twin:
                where = f"is on {pads[pin]}" if pads[pin] else "is open"
                found.append(f"{'.'.join(pin)} {where} on the board, not {shown}")
    for twin, nets in joined.items():
        if twin and len(nets) > 1:
            found.append(f"{' and '.join(nets)} are one net on the board")
    return found
