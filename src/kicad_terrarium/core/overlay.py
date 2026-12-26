"""Lay one footprint on another, and say which pads don't meet."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from kicad_terrarium.core.pads import EXACT, Pad, Span, is_mounting_pad, read_holes, read_pads

_SAME_PLACE = 0.75
_PARTLY_THERE = 0.6
_MAIN_PLACE = 0.5
_SAME_HOLE = 0.1

Pads = Mapping[str, Sequence[Pad]]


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
    return [pad for pad in places if pad.area >= _MAIN_PLACE * max(pad.area for pad in places)]


def _best_shift(ways: Iterable[Span]) -> float:
    """The move that suits the most pads, given how far each has to go and may be off."""
    edges = sorted(
        edge
        for way, room in ways
        for edge in ((way - room - EXACT, False), (way + room + EXACT, True))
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


@dataclass(frozen=True)
class Drift:
    """What one version of a footprint has otherwise than another: pads, holes, or both.

    A pad is elsewhere or has another number, and a hole is elsewhere or has another size.
    ``lacks`` says that a pad isn't there at all, and ``moves`` that anything is elsewhere.
    """

    pads: bool
    holes: bool
    lacks: bool
    moves: bool

    @property
    def contacts(self) -> list[str]:
        return [word for word in ("pads", "holes") if getattr(self, word)]

    def __bool__(self) -> bool:
        return self.pads or self.holes


def _same_hole(hole: Pad, other: Pad) -> bool:
    return max(hole.distance(other), abs(hole.hole - other.hole)) <= _SAME_HOLE


def compare_versions(own: str, other: str) -> Drift:
    """What updating a footprint from one version of its file to another would change.

    KiCad puts the new version exactly where the old one was, so nothing is lined up first.
    Pads that only have another shape or size don't count, because KiCad has drawn many of its
    own again. It has also given the shields of many connectors another number. So a pad only
    counts as renumbered if the other version has its number somewhere else.
    """
    drawn = read_pads(own)
    here, there = _by_name(drawn), _by_name(read_pads(other))
    found = _differences(here, there)
    renumbered = any(
        pad.name in there and not any(partner.covers(pad) for partner in there[pad.name])
        for pad in drawn
    )
    resized = any(
        pad.distance(partner) <= _SAME_HOLE < abs(pad.hole - partner.hole)
        for name, places in here.items()
        for pad in places
        for partner in there.get(name, ())
    )
    bare, bare_there = read_holes(own), read_holes(other)
    moved = any(
        not any(_same_hole(hole, partner) for partner in partners)
        for holes, partners in ((bare, bare_there), (bare_there, bare))
        for hole in holes
    )
    pads = bool(found.missing or found.extra or found.moved) or renumbered
    return Drift(
        pads=pads,
        holes=moved or resized or bool(found.no_hole),
        lacks=bool(found.missing),
        moves=pads or moved,
    )
