"""Whether a board still has the parts and connections of its schematic."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping

from kicad_terrarium.core.footprints import (
    board_footprints,
    pad_names,
    placed_reference,
    read_board,
)
from kicad_terrarium.core.matching import listed, number_order
from kicad_terrarium.core.net_names import is_unnamed
from kicad_terrarium.core.netlist import Netlist, NetPart, plain_name
from kicad_terrarium.core.sexpr import Node, parse

_SHOWN = 6
_MOST_PARTS = 20

Pad = tuple[str, str]
Pads = Mapping[Pad, Collection[str]]
Said = tuple[str, str]


def board_differences(netlist: Netlist, board: str) -> list[str] | None:
    """Where the board isn't as the schematic is now, or None if no part is on it yet.

    Nets are compared by the pads that they join. KiCad makes up a name for every net that has
    none, and older versions made up others.
    """
    placed: dict[str, list[Node]] = {}
    for footprint in board_footprints(read_board(board)):
        placed.setdefault(placed_reference(footprint), []).append(footprint)
    if not placed.keys() & netlist.parts.keys() and not any(
        _is_part(reference, footprint)
        for reference, footprints in placed.items()
        for footprint in footprints
    ):
        return None
    pads = _pads(board, placed)
    connected = {reference for (reference, _number), nets in pads.items() if nets}
    alike: dict[Said, list[str]] = defaultdict(list)
    for reference in sorted(netlist.parts.keys() - netlist.doubled.keys(), key=number_order):
        copies = placed.get(reference, [])
        for said in _about_part(netlist, netlist.parts[reference], copies, pads):
            alike[said].append(reference)
    found = [
        f"{_some(references, _MOST_PARTS)} {one if len(references) == 1 else several}"
        for (one, several), references in alike.items()
    ]
    if extra := [
        reference or "a part without a reference"
        for reference in sorted(connected - netlist.parts.keys(), key=number_order)
        if not all(map(_is_meant_to_be_alone, placed[reference]))
    ]:
        found.append(f"only on the board: {_some(extra)}")
    return [*found, *_apart(netlist, pads), *_joined(netlist, pads)]


def _some(items: list[str], most: int = _SHOWN) -> str:
    more = len(items) - most
    return listed([*items[:most], f"{more} more"] if more > 0 else items)


def _named(pads: Iterable[Pad]) -> list[str]:
    return [".".join(pad) for pad in pads]


def _marks(footprint: Node) -> set[str]:
    marks = footprint.first("attr")
    return {word.text for word in marks.words} if marks is not None else set()


def _is_meant_to_be_alone(footprint: Node) -> bool:
    """Whether somebody said that this footprint, such as a hole, isn't in the schematic."""
    return "board_only" in _marks(footprint)


def _is_part(reference: str, footprint: Node) -> bool:
    """Whether this looks like a part of some schematic, and not like a hole or a logo.

    KiCad calls everything that somebody adds in the board editor ``REF**``.
    """
    marks = _marks(footprint)
    return (
        reference[-1:].isdecimal()
        and bool(pad_names(footprint))
        and "board_only" not in marks
        and not {"exclude_from_bom", "exclude_from_pos_files"} <= marks
    )


def _pads(board: str, placed: Mapping[str, list[Node]]) -> dict[Pad, list[str]]:
    """The nets that connect every pad number on the board to others."""
    found: dict[Pad, dict[str, None]] = {}
    for reference, copies in placed.items():
        for pad in (pad for copy in copies for pad in copy.all("pad") if pad.text()):
            nets = found.setdefault((reference, pad.text() or ""), {})
            net = parse(board[pad.start : pad.end], "pad", everything=True).first("net")
            name = net.words[-1].text if net is not None and net.words else ""
            if name and not name.startswith("unconnected-("):
                nets[plain_name(name)] = None
    used = Counter(net for nets in found.values() for net in nets)
    return {pad: [net for net in nets if used[net] > 1] for pad, nets in found.items()}


def _about_part(netlist: Netlist, part: NetPart, copies: list[Node], pads: Pads) -> Iterator[Said]:
    """What is otherwise about one part, in the words for one part and for several alike."""
    if not copies:
        if part.on_board and part.footprint:
            yield "isn't on the board", "aren't on the board"
        elif part.on_board and part.pins:
            yield (
                "isn't on the board, because it has no footprint",
                "aren't on the board, because they have no footprint",
            )
        return
    names = {(copy.text() or "").rpartition(":")[2] for copy in copies}
    wanted = part.footprint.rpartition(":")[2]
    if wanted and wanted not in names:
        other = f"the footprint {min(names)} on the board, not {wanted}"
        yield f"has {other}", f"have {other}"
    missing = {
        pin.number: None
        for pin in part.pins
        if pin.number
        and (part.reference, pin.number) not in pads
        and len(netlist.nets.get(pin.net, ())) > 1
    }
    if missing:
        lacks = f"no pad {', '.join(missing)} on the board"
        yield f"has {lacks}", f"have {lacks}"


def _apart(netlist: Netlist, pads: Pads) -> Iterator[str]:
    """Pins of one net whose pads aren't together, and nets that became one.

    A number can be on several nets, if the part has several pins and pads with it.
    """
    here: dict[str, list[Pad]] = {}
    twins: dict[str, str] = {}
    allowed: dict[Pad, set[str]] = defaultdict(set)
    for net, places in netlist.nets.items():
        numbers = dict.fromkeys((reference, pin.number) for reference, pin in places)
        here[net] = [pad for pad in numbers if pad in pads]
        counted = Counter(name for pad in here[net] for name in pads[pad])
        if counted:
            twins[net] = net if net in counted else counted.most_common(1)[0][0]
            for pad in here[net]:
                allowed[pad].add(twins[net])
        elif len(here[net]) > 1:
            wanted = "joined" if is_unnamed(net) else f"on {net}"
            yield f"{_some(_named(here[net]))} are open on the board, not {wanted}"
    for net, twin in twins.items():
        first = next(pad for pad in here[net] if twin in pads[pad])
        wanted = f"with {'.'.join(first)}" if is_unnamed(net) else f"on {net}"
        for pad in here[net]:
            others = [name for name in pads[pad] if name not in allowed[pad]]
            if others or twin not in pads[pad]:
                where = f"on {listed(others)}" if others else "open"
                yield f"{'.'.join(pad)} is {where} on the board, not {wanted}"
    shared = Counter(pad for joined in here.values() for pad in joined)
    same: dict[str, list[str]] = defaultdict(list)
    for net, twin in twins.items():
        if any(twin in pads[pad] and shared[pad] == 1 for pad in here[net]):
            same[twin].append(net)
    for nets in same.values():
        if len(nets) > 1:
            yield f"{listed(nets)} are one net on the board"


def _joined(netlist: Netlist, pads: Pads) -> Iterator[str]:
    """Open pins whose pads are connected to others."""
    unused = {
        (part.reference, pin.number)
        for part in netlist.parts.values()
        for pin in part.pins
        if not pin.net or (is_unnamed(pin.net) and len(netlist.nets[pin.net]) < 2)
    }
    together: dict[str, list[Pad]] = defaultdict(list)
    for pad, nets in pads.items():
        for net in nets:
            together[net].append(pad)
    for net, joined in together.items():
        loose = _named(pad for pad in joined if pad in unused)
        if loose:
            verb = "is" if len(loose) == 1 else "are"
            yield f"{_some(loose)} {verb} on {net} on the board, but open in the schematic"
