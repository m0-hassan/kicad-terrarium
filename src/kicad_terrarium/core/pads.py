"""Where a footprint's pads are, and whether two footprints put them in the same places."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from statistics import median_low

from kicad_terrarium.core.footprints import read_footprint
from kicad_terrarium.core.sexpr import Node, SExprError, Word, parse

_FEWEST_IN_A_RING = 5
_FEWEST_AROUND_A_THERMAL_PAD = 4
_MIDDLE_OF_A_RING = 0.2
_MUCH_LARGER = 2.0
_NOTHING_CONNECTED = "unconnected-("
_SAME_PLACE = 0.75
_PARTLY_THERE = 0.6
_LARGE_ENOUGH = 0.5
_HOLE_CLEARANCE = 0.2
_GAP_BETWEEN_PIECES = 0.6
_EXACT = 1e-6
_CORNERS = {"xy", "start", "mid", "end"}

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
            return self.hole > 0 and self.hole >= other.hole - _HOLE_CLEARANCE - _EXACT
        return (
            self.width >= _LARGE_ENOUGH * other.width - _EXACT
            and self.height >= _LARGE_ENOUGH * other.height - _EXACT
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
            way > room + _EXACT for way, room in zip(ways, self.room(other, shared), strict=True)
        ):
            return False
        if other.hole and self.is_large_enough(other):
            return True
        across = _shared(ways[0], self.width, other.width)
        return across * _shared(ways[1], self.height, other.height) >= shared - _EXACT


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
    level, upright = (max(abs(part), _EXACT) for part in _rotated(1, 0, degrees))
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


def _sides(node: Node) -> set[str]:
    layers = node.first("layers")
    return {word.text for word in layers.words if word.text.endswith(".Cu")} if layers else {"*.Cu"}


def read_pads(text: str) -> list[Pad]:
    """The named copper pads of a footprint file, as a part on the front meets them.

    A thermal pad often has copper on the back too, which no lead ever touches.
    """
    front: list[Pad] = []
    back: list[Pad] = []
    for node in read_footprint(text, everything=True).all("pad"):
        name, sides = node.text(), _sides(node)
        if name and sides and node.text(1) != "np_thru_hole":
            (back if sides == {"B.Cu"} else front).append(_read_pad(node, name))
    names = {pad.name for pad in front}
    return front + [pad for pad in back if pad.name not in names]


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


def connected_pads(text: str, copies: list[Node], names: Collection[str]) -> frozenset[str]:
    """Those of some pads that lead somewhere on the board, which ``text`` is the file of.

    KiCad also gives a pad a net of its own while nothing is connected to its pin.
    """
    pads = (pad for footprint in copies for pad in footprint.all("pad") if pad.text() in names)
    found = set()
    for pad in pads:
        net = parse(text[pad.start : pad.end], "pad", everything=True).first("net")
        name = net.words[-1].text if net is not None and net.words else ""
        if name and not name.startswith(_NOTHING_CONNECTED):
            found.add(pad.text() or "")
    return frozenset(found)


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
    outermost: dict[int, tuple[float, float]] = {}
    for pad in pads:
        if not pad.name.isdecimal() or pad.area > largest:
            continue
        x, y = pad.x - middle_x, middle_y - pad.y
        place = math.hypot(x, y), math.atan2(y, x)
        outermost[int(pad.name)] = max(place, outermost.get(int(pad.name), place))
    if not outermost or sorted(outermost) != list(range(1, len(outermost) + 1)):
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


@dataclass(frozen=True)
class PadDifferences:
    """How a footprint's pads differ from those of the package it should be.

    Pads that are ``askew`` or ``small`` may still work, because land patterns vary, and so
    may one that is ``bare`` where a second, smaller lead of the same pin would be. The others
    can't be right. A pin has ``no_hole`` when it finds none that it fits through.
    """

    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()
    moved: tuple[tuple[str, float], ...] = ()
    no_hole: tuple[str, ...] = ()
    askew: tuple[tuple[str, float], ...] = ()
    small: tuple[str, ...] = ()
    bare: tuple[str, ...] = ()
    mirrored: bool = False

    @property
    def wrong(self) -> int:
        return len(self.missing) + len(self.extra) + len(self.moved) + len(self.no_hole)

    @property
    def doubtful(self) -> int:
        return len(self.askew) + len(self.small) + len(self.bare)

    def __bool__(self) -> bool:
        return self.wrong + self.doubtful > 0


Pads = Mapping[str, Sequence[Pad]]


def is_mounting_pad(name: str) -> bool:
    """Whether a pad only holds the part, going by the usual names. KiCad's own is ``MP``."""
    return name.startswith(("MP", "MH", "MECH"))


def _whole(pieces: Sequence[Pad]) -> Pad:
    largest = max(pieces, key=lambda pad: pad.area)
    if largest.hole:
        return largest
    left = min(pad.x - pad.width / 2 for pad in pieces)
    right = max(pad.x + pad.width / 2 for pad in pieces)
    top = min(pad.y - pad.height / 2 for pad in pieces)
    bottom = max(pad.y + pad.height / 2 for pad in pieces)
    return Pad(largest.name, (left + right) / 2, (top + bottom) / 2, right - left, bottom - top)


def _by_name(pads: Iterable[Pad]) -> dict[str, list[Pad]]:
    """Every pad name with its places, the largest first.

    Thermal pads are often split into squares or dotted with vias; those are one place.
    """
    named: defaultdict[str, list[list[Pad]]] = defaultdict(list)
    for pad in pads:
        groups = named[pad.name]
        near = [group for group in groups if any(pad.joins(other) for other in group)]
        apart = [group for group in groups if group not in near]
        named[pad.name] = [*apart, [pad, *(other for group in near for other in group)]]
    return {
        name: sorted(map(_whole, groups), key=lambda pad: -pad.area)
        for name, groups in named.items()
    }


def _main_places(places: Sequence[Pad]) -> list[Pad]:
    """Without leads that are much smaller than their tab, because some makers cut them off."""
    return [pad for pad in places if pad.area >= _LARGE_ENOUGH * max(pad.area for pad in places)]


def _best_shift(ways: Iterable[Span]) -> float:
    """The move that suits the most pads, given how far each has to go and may be off."""
    edges = sorted(
        edge
        for way, room in ways
        for edge in ((way - room - _EXACT, False), (way + room + _EXACT, True))
    )
    start = suited = most = 0
    for index, (_place, closes) in enumerate(edges):
        suited += -1 if closes else 1
        if suited > most:
            start, most = index, suited
    return (edges[start][0] + edges[start + 1][0]) / 2


def _lined_up(own: Pads, wanted: Pads, shared: float) -> Pads | None:
    """A footprint moved to where most of its pads share this part with the package's."""
    pairs = [
        (here, there, here.room(there, shared))
        for name, places in wanted.items()
        if name in own
        for here in _main_places(own[name])
        for there in _main_places(places)
    ]
    if not pairs:
        return None
    across = _best_shift((there.x - here.x, room[0]) for here, there, room in pairs)
    down = _best_shift((there.y - here.y, room[1]) for here, there, room in pairs)
    return {
        name: [replace(pad, x=pad.x + across, y=pad.y + down) for pad in pads]
        for name, pads in own.items()
    }


def _differences(own: Pads, wanted: Pads) -> PadDifferences:
    """What is different between two footprints that lie on each other.

    Thermal and mounting pads go by many names. So a pad whose name the package doesn't
    know may stand in for one that this footprint lacks, but never for one that it has in
    the wrong place. A thermal pad may also have the name of a pin, such as the ground pin.
    Under any name, a pad has to be large enough and to have the hole that the lead needs.
    """

    def unmet_places(name: str) -> list[Pad]:
        return [
            place
            for place in _main_places(wanted.get(name, ()))
            if not any(
                pad.takes(place, _SAME_PLACE) and pad.is_large_enough(place)
                for pad in own.get(name, ())
            )
        ]

    in_place = {name: pads for name, pads in own.items() if not unmet_places(name)}
    unknown = {name: pads for name, pads in own.items() if name not in wanted}
    standing_in: set[str] = set()
    missing: list[str] = []
    no_hole: list[str] = []
    small: list[str] = []
    bare: list[str] = []
    moved: list[tuple[str, float]] = []
    askew: list[tuple[str, float]] = []
    for name, places in wanted.items():
        mine, main, unmet = own.get(name, ()), _main_places(places), unmet_places(name)
        partly = any(pad.takes(place, _SAME_PLACE) for pad in mine for place in places)
        renamed = in_place if not mine else unknown if partly else {}
        cut_off = [place for place in places if place not in main and not place.hole]
        if not unmet and not all(
            any(pad.takes(place, _PARTLY_THERE) for pad in mine) for place in cut_off
        ):
            bare.append(name)
        for place in unmet:
            others = [
                pad for pads in renamed.values() for pad in pads if pad.takes(place, _SAME_PLACE)
            ]
            standing_in |= {pad.name for pad in others}
            if any(pad.is_large_enough(place) for pad in others):
                continue
            here = [*others, *(pad for pad in mine if pad.takes(place, _SAME_PLACE))]
            nearest = min((pad.distance(place) for pad in mine), default=0.0)
            if here:
                (no_hole if place.hole else small).append(here[0].name)
            elif not mine:
                missing.append(name)
            elif not place.hole and any(pad.takes(place, _PARTLY_THERE) for pad in mine):
                askew.append((name, nearest))
            else:
                moved.append((name, nearest))
            break
    return PadDifferences(
        missing=tuple(missing),
        extra=tuple(
            name for name in unknown if name not in standing_in and not is_mounting_pad(name)
        ),
        moved=tuple(moved),
        no_hole=tuple(no_hole),
        askew=tuple(askew),
        small=tuple(small),
        bare=tuple(bare),
    )


def compare_pads(pads: Iterable[Pad], package: Iterable[Pad]) -> PadDifferences:
    """What is different when a footprint is laid on the package it should be.

    The two may be drawn at different angles and around different origins.
    """
    wanted = _by_name(package)

    def best(own: Pads) -> PadDifferences:
        results = [PadDifferences(missing=tuple(wanted), extra=tuple(own))]
        for _quarter in range(4):
            for shared in (_SAME_PLACE, _PARTLY_THERE):
                placed = _lined_up(own, wanted, shared)
                if placed is not None:
                    results.append(_differences(placed, wanted))
            own = {name: [pad.turned() for pad in places] for name, places in own.items()}
        return min(
            results,
            key=lambda item: (
                item.wrong,
                item.doubtful,
                sum(off for _name, off in item.moved + item.askew),
            ),
        )

    drawn = _by_name(pads)
    found = best(drawn)
    if found.wrong:
        mirror = {name: [pad.flipped() for pad in places] for name, places in drawn.items()}
        if not best(mirror).wrong:
            return replace(found, mirrored=True)
    return found
