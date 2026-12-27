"""Where a footprint's pads are, how large they are, and what their order says."""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from statistics import median_low
from typing import NamedTuple

from kicad_terrarium.core.footprints import copper_layers, lead_pads, read_footprint
from kicad_terrarium.core.sexpr import Node, SExprError, Word, parse

EXACT = 1e-6
_FEWEST_IN_A_RING = 5
_FEWEST_AROUND_A_THERMAL_PAD = 4
_MIDDLE_OF_A_RING = 0.2
_MUCH_LARGER = 2.0
_NOTHING_CONNECTED = "unconnected-("
_LARGE_ENOUGH = 0.5
_HOLE_CLEARANCE = 0.2
_GAP_BETWEEN_PIECES = 0.6
_CORNERS = {"xy", "start", "mid", "end"}
_PRINTED = {"fp_line", "fp_poly", "fp_rect", "fp_arc"}

Span = tuple[float, float]


@dataclass(frozen=True)
class Pad:
    """Where one lead goes, as an upright rectangle in millimetres. KiCad's y axis points down.

    ``hole`` is the narrowest width of the pad's hole, or 0 for a pad without one.
    """

    name: str
    x: float
    y: float
    width: float
    height: float
    hole: float = 0.0

    @property
    def area(self) -> float:
        return self.width * self.height

    def turned(self) -> Pad:
        """The pad after the footprint made a quarter turn."""
        return replace(self, x=-self.y, y=self.x, width=self.height, height=self.width)

    def flipped(self) -> Pad:
        """The pad in a mirror image of the footprint."""
        return replace(self, x=-self.x)

    def distance(self, other: Pad) -> float:
        return math.hypot(self.x - other.x, self.y - other.y)

    def covers(self, other: Pad) -> bool:
        """Whether the middle of the other pad is on this one."""
        across, down = abs(self.x - other.x), abs(self.y - other.y)
        return across <= self.width / 2 + EXACT and down <= self.height / 2 + EXACT

    def joins(self, other: Pad) -> bool:
        """Whether two pads of one name are pieces of a single larger one."""
        gap = max(
            abs(self.x - other.x) - (self.width + other.width) / 2,
            abs(self.y - other.y) - (self.height + other.height) / 2,
        )
        return gap <= _GAP_BETWEEN_PIECES and not (self.hole and other.hole)

    def is_large_enough(self, other: Pad) -> bool:
        """Whether this pad has at least half the length and width, or the hole for the pin."""
        if other.hole:
            return self.hole > 0 and self.hole >= other.hole - _HOLE_CLEARANCE - EXACT
        return (
            self.width >= _LARGE_ENOUGH * other.width - EXACT
            and self.height >= _LARGE_ENOUGH * other.height - EXACT
        )

    def room(self, other: Pad, shared: float) -> Span:
        """How far this pad may be off, across or down, and still take the other one's lead."""
        if other.hole and self.is_large_enough(other):
            play = (self.hole - other.hole + _HOLE_CLEARANCE) / 2
            return play, play
        return (
            _room(self.width, other.width, shared),
            _room(self.height, other.height, shared),
        )

    def takes(self, other: Pad, shared: float) -> bool:
        """Whether the lead for the other pad lands on this one.

        Nobody draws the edges of a pad alike, so the two only have to share this part of
        the smaller one. The middle of the other, where the lead sits, has to be covered.
        """
        ways = abs(self.x - other.x), abs(self.y - other.y)
        if any(
            way > room + EXACT for way, room in zip(ways, self.room(other, shared), strict=True)
        ):
            return False
        if other.hole and self.is_large_enough(other):
            return True
        across = _shared(ways[0], self.width, other.width)
        return across * _shared(ways[1], self.height, other.height) >= shared - EXACT


def _room(own: float, wanted: float, shared: float) -> float:
    return min((own + wanted) / 2 - shared * min(own, wanted), own / 2)


def _shared(way: float, own: float, wanted: float) -> float:
    """How much of the shorter length both cover when their middles are this far apart."""
    shorter = min(own, wanted)
    return min(1.0, ((own + wanted) / 2 - way) / shorter) if shorter else 1.0


def _number(word: Word) -> float:
    try:
        value = float(word.text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise SExprError(f"a pad has {word.text!r} where a number should be")
    return value


def _numbers(node: Node | None, count: int) -> list[float]:
    values = [_number(word) for word in node.words[:count]] if node is not None else []
    return values + [0.0] * (count - len(values))


def _rotated(x: float, y: float, degrees: float) -> Span:
    angle = math.radians(degrees)
    return x * math.cos(angle) + y * math.sin(angle), y * math.cos(angle) - x * math.sin(angle)


def _reach(width: float, height: float, degrees: float) -> Span:
    """How wide and how high a turned pad is through its middle."""
    level, upright = (max(abs(part), EXACT) for part in _rotated(1, 0, degrees))
    return min(width / level, height / upright), min(width / upright, height / level)


def _read_pad(node: Node, name: str) -> Pad:
    """One pad, placed by its hole if it has one and by its copper otherwise."""
    x, y, angle = _numbers(node.first("at"), 3)
    width, height = _numbers(node.first("size"), 2)
    drill = node.first("drill")
    holes = [_number(word) for word in drill.words if word.text != "oval"] if drill else []
    right, down = _numbers(drill.first("offset") if drill else None, 2)
    across, along = [right - width / 2, right + width / 2], [down - height / 2, down + height / 2]
    for shapes in node.all("primitives"):
        for corner in shapes.walk():
            if corner.head in _CORNERS:
                right, down = _numbers(corner, 2)
                across.append(right)
                along.append(down)
    width, height = max(across) - min(across), max(along) - min(along)
    if not holes:
        middle = (max(across) + min(across)) / 2, (max(along) + min(along)) / 2
        right, down = _rotated(*middle, angle)
        x, y = x + right, y + down
    return Pad(name, x, y, *_reach(width, height, angle), min(holes, default=0.0))


def _on_each_side(text: str) -> tuple[list[Pad], list[Pad]]:
    """The named copper pads that a part on the front meets, and those only on the back."""
    front: list[Pad] = []
    back: list[Pad] = []
    for node in lead_pads(read_footprint(text, everything=True)):
        pads = back if copper_layers(node) == {"B.Cu"} else front
        pads.append(_read_pad(node, node.text() or ""))
    return front, back


def is_printed(item: Node) -> bool:
    """Whether a line or a shape of a footprint is part of its silkscreen."""
    layer = item.value_of("layer") or ""
    return item.head in _PRINTED and layer.endswith((".SilkS", ".Silkscreen"))


def printed_places(text: str) -> frozenset[float]:
    """How far to the left and right the lines of a footprint's silkscreen reach.

    These places are the same on both sides of a board, because a part is turned over from top to
    bottom.
    """
    found: set[float] = set()
    for item in read_footprint(text, everything=True).children:
        if is_printed(item):
            corners = (corner for corner in item.walk() if corner.head in _CORNERS)
            found.update(round(_numbers(corner, 1)[0], 2) + 0.0 for corner in corners)
    return frozenset(found)


def is_reversible(text: str) -> bool:
    """Whether a footprint has the same pads on both sides, for a part on either of them.

    A single one says nothing, because the thermal pad of a chip often has copper on the back.
    """
    front, back = _on_each_side(text)
    return len({pad.name for pad in front} & {pad.name for pad in back}) > 1


def read_pads(text: str) -> list[Pad]:
    """The named copper pads of a footprint file, as a part on the front meets them.

    A thermal pad often has copper on the back too, which no lead ever touches.
    """
    front, back = _on_each_side(text)
    names = {pad.name for pad in front}
    return front + [pad for pad in back if pad.name not in names]


def read_holes(text: str) -> list[Pad]:
    """The holes of a footprint file that no pin goes to, such as those for screws and pegs."""
    nodes = read_footprint(text, everything=True).all("pad")
    free = (node for node in nodes if node.text(1) == "np_thru_hole" or not node.text())
    return [pad for node in free if (pad := _read_pad(node, "")).hole]


def is_mounting_pad(name: str) -> bool:
    """Whether a pad only holds the part, going by the usual names. KiCad's own is ``MP``."""
    return name.startswith(("MP", "MH", "MECH"))


def thermal_pad(pads: Sequence[Pad]) -> str | None:
    """The name of the largest pad if it lies in the middle of all others."""
    largest = max(pads, key=lambda pad: pad.area, default=None)
    others = [pad for pad in pads if largest is not None and pad.name != largest.name]
    if largest is None or len(others) < _FEWEST_AROUND_A_THERMAL_PAD:
        return None
    inside = min(pad.x for pad in others) < largest.x < max(pad.x for pad in others) and (
        min(pad.y for pad in others) < largest.y < max(pad.y for pad in others)
    )
    return largest.name if inside else None


def tab(pads: Sequence[Pad]) -> str | None:
    """The name of the pad for the tab of a package, which is at least twice as large as others."""
    largest = max(pads, key=lambda pad: pad.area, default=None)
    others = [pad.area for pad in pads if largest is not None and pad.name != largest.name]
    return largest.name if largest and others and largest.area >= 2 * max(others) else None


def is_through_hole(footprint: Node) -> bool:
    """Whether every pad that a pin can connect to has a hole for it."""
    kinds = {pad.text(1) for pad in footprint.all("pad") if pad.text()}
    return kinds == {"thru_hole"}


class ConnectedPad(NamedTuple):
    """A pad on the board and its net.

    When the net comes from the schematic, KiCad writes down what the pin there is called and which
    kind it is. Without both, somebody gave the pad its net on the board: ``by_hand``. That is only
    sure if the board has such names at all. See ``names_its_pins``.
    """

    name: str
    net: str
    by_hand: bool


def names_its_pins(text: str) -> bool:
    """Whether a board has the names of the pins beside its nets.

    One that a script made has none, and neither has one that KiCad 5 was the last to update.
    """
    return "(pintype " in text or "(pinfunction " in text


def connected_pads(text: str, copies: list[Node], names: Collection[str]) -> list[ConnectedPad]:
    """Every pad with one of these names that leads somewhere on the board.

    ``text`` is the file of the board. KiCad also gives a pad a net of its own while nothing is
    connected to its pin.
    """
    found = []
    for pad in (pad for footprint in copies for pad in footprint.all("pad")):
        name = pad.text() or ""
        if name in names:
            whole = parse(text[pad.start : pad.end], "pad", everything=True)
            net = whole.first("net")
            called = net.words[-1].text if net is not None and net.words else ""
            if called and not called.startswith(_NOTHING_CONNECTED):
                by_hand = not (whole.value_of("pintype") or whole.value_of("pinfunction"))
                found.append(ConnectedPad(name, called, by_hand))
    return found


def pad_nets(text: str, copies: list[Node], names: Collection[str]) -> dict[str, set[str]]:
    """The nets of some pads that lead somewhere on the board, by the names of the pads."""
    found: dict[str, set[str]] = {}
    for pad in connected_pads(text, copies, names):
        found.setdefault(pad.name, set()).add(pad.net)
    return found


def runs_clockwise(pads: Sequence[Pad]) -> bool:
    """Whether pads 1, 2, 3 and so on go round the part clockwise, seen from above.

    Nearly every chip package counts the other way, so this is typical of a footprint
    drawn from a bottom view. A pad in the middle is left out, and so are those that are much
    larger than most, such as the tabs of a plug. Pads that aren't one round trip, such as the
    two rows of a pin header, get no verdict.
    """
    if len(pads) < _FEWEST_IN_A_RING:
        return False
    middle_x = (min(pad.x for pad in pads) + max(pad.x for pad in pads)) / 2
    middle_y = (min(pad.y for pad in pads) + max(pad.y for pad in pads)) / 2
    largest = _MUCH_LARGER * median_low(pad.area for pad in pads)
    numbers: set[int] = set()
    outermost: dict[int, tuple[float, float]] = {}
    for pad in pads:
        if not pad.name.isdecimal():
            continue
        numbers.add(int(pad.name))
        if pad.area > largest:
            continue
        x, y = pad.x - middle_x, middle_y - pad.y
        place = math.hypot(x, y), math.atan2(y, x)
        outermost[int(pad.name)] = max(place, outermost.get(int(pad.name), place))
    if not outermost or numbers != set(range(1, len(numbers) + 1)):
        return False
    edge = _MIDDLE_OF_A_RING * max(distance for distance, _angle in outermost.values())
    angles = [angle for _number, (distance, angle) in sorted(outermost.items()) if distance > edge]
    if len(angles) < _FEWEST_IN_A_RING:
        return False
    steps = [
        (later - earlier + math.pi) % math.tau - math.pi
        for earlier, later in zip(angles, [*angles[1:], angles[0]], strict=True)
    ]
    return max(steps) < 0 and math.isclose(sum(steps), -math.tau, rel_tol=1e-6)


def is_flat_and_clockwise(pads: Sequence[Pad]) -> bool:
    """Whether a footprint for soldering on the surface has its pads numbered clockwise.

    One numbered contact may have holes, because the thermal pad of a chip often has some.
    """
    drilled = {pad.name for pad in pads if pad.hole and pad.name}
    is_flat = not drilled or (len(drilled) == 1 and min(drilled).isdecimal())
    return is_flat and runs_clockwise([pad for pad in pads if not pad.hole])
