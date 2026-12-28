"""Whether a symbol, its footprint and its datasheet describe the same part.

The checks without a datasheet only report what is wrong for nearly every part, because
nothing in the files says which package was meant. ``DEVELOPMENT.md`` has the reason for
each one.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from kicad_terrarium.core.contacts import (
    is_left_out,
    is_shell,
    numbers_differ,
    pads_left_over,
)
from kicad_terrarium.core.datasheets import Datasheet
from kicad_terrarium.core.fingerprints import LostPins
from kicad_terrarium.core.footprints import pad_names, read_footprint
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.kicad import OLDEST_SUPPORTED, KicadSetup
from kicad_terrarium.core.known_parts import KicadsPins
from kicad_terrarium.core.models import DiagnosticLevel, FootprintId
from kicad_terrarium.core.overlay import PadDifferences, compare_pads
from kicad_terrarium.core.pads import (
    Pad,
    is_flat_and_clockwise,
    is_mounting_pad,
    is_reversible,
    read_pads,
    tab,
    thermal_pad,
)
from kicad_terrarium.core.pin_names import compare_pins, is_ground, is_thermal_pad
from kicad_terrarium.core.pin_orders import fitting_symbol, wrong_order
from kicad_terrarium.core.stock import stock_libraries

Problem = tuple[DiagnosticLevel, str, str]

NO_FOOTPRINT = FootprintId("", "")

_DIODE_LIBRARIES = ("Diode_SMD", "Diode_THT", "LED_SMD", "LED_THT")
_BOTH_WAYS = re.compile(r"\d(B|BA|C|CA)(?![A-Z\d])", re.IGNORECASE)
_CHIP = re.compile(r"(U|IC|Q)\d")
_CONNECTOR = re.compile(r"(J|P|CN|CONN?|USB)\d")
_ACTIVE_PART = re.compile(r"(U|IC|Q|D|X|Y)\d")
_ROW_OF_CONTACTS = re.compile(r"_(\d+)x(\d+)(?:_|$)")
_MODULES = {"Module", "RF_Module"}
_NOTHING_LEADS_TO = "nothing on the board is connected to"
_SAYS_CLOCKWISE = re.compile(r"clockwise|reverse|mirror", re.IGNORECASE)
_HAS_A_LETTER = re.compile(r"[^\W\d_]")
_GROUND_LUG = "G"
_MOST_SPELLED_OUT = 4
_MOST_LEFT_OVER = 8
_MOST_LEFT_OUT, _FEW_LEADS = 2, 8


@dataclass(frozen=True)
class Pair:
    """One symbol on one footprint, however often a project places the two together.

    ``footprint`` is ``NO_FOOTPRINT`` for a part that only its datasheet can be compared with.
    ``module`` is the footprint's text, or None when this computer doesn't have it.
    ``placed`` are the pads that the part has on the board, or None when it isn't there. Those
    without a pin that somebody has connected on the board aren't among them.
    ``unconnected`` are the pins that lead nowhere or are marked so, and may have no pad.
    ``made`` has each version of the pads that the part has on the board, as a library would have
    it. It is only there if the datasheet names a package to compare it with, or if nothing else
    says how large the pads are and it matters: a thermal one is missing, or a chip has more pads
    than pins. ``anode_first`` says
    that pin 1 is the anode of a diode, and that pin 2 is the cathode. ``suits_other_way`` says
    that its connections make more sense the other way round, and ``redrawn`` that the part has
    another silkscreen on the board, where a diode has its mark. ``shipped``
    says that KiCad's own symbol asks for this footprint. ``both_ways`` says that a diode has no
    right way round, going by the name of the part. ``kicads`` are the pins of KiCad's symbol for
    this part and package, or None if it has no such symbol. ``wired_to_fit`` says that a
    transistor has its legs in another order than its package, but is wired as if it hadn't.
    ``borrowed`` says that the part is another one than the symbol is named after.

    The last four are about pins without a pad. ``reached`` are those whose net another pin leads
    to that has one. ``by_hand`` has those whose net somebody gave to a pad that no pin is numbered
    for, with that pad. ``unused`` are those that nothing on the board is connected to, and ``idle``
    says that nothing at all is connected to the part.
    """

    symbol: str
    pins: Mapping[str, str]
    footprint: FootprintId
    module: str | None
    datasheet: Datasheet | None = None
    unconnected: frozenset[str] = frozenset()
    placed: frozenset[str] | None = None
    made: tuple[str, ...] = ()
    anode_first: bool = False
    suits_other_way: bool = False
    redrawn: bool = False
    shipped: bool = False
    both_ways: bool = False
    kicads: KicadsPins | None = None
    wired_to_fit: bool = False
    borrowed: bool = False
    reached: frozenset[str] = frozenset()
    by_hand: tuple[tuple[str, str], ...] = ()
    unused: frozenset[str] = frozenset()
    idle: bool = False


def is_active(reference: str) -> bool:
    """Whether a part is a chip, a transistor, a diode or a crystal, going by its reference."""
    return _ACTIVE_PART.match(reference) is not None


def is_chip_or_transistor(reference: str) -> bool:
    """Whether a part is a chip or a transistor, going by its reference."""
    return _CHIP.match(reference) is not None


def works_both_ways(name: str) -> bool:
    """Whether a diode protects against both polarities, going by the end of its order number."""
    return _BOTH_WAYS.search(name) is not None


def _needs_every_pad(pair: Pair, references: Iterable[str]) -> bool:
    """Whether a pad without a pin is worth a look.

    The maker of a chip says what each of its pads needs. Plugs, switches and the like have
    tabs and contacts that many designs leave open, so there only a symbol with fewer pins than
    the ``1x04`` in the footprint's name counts.
    """
    if any(map(is_active, references)):
        return True
    row = _ROW_OF_CONTACTS.search(pair.footprint.name)
    return row is not None and int(row[1]) * int(row[2]) > len(pair.pins)


def number_order(name: str) -> list[tuple[bool, int, str]]:
    """A sorting key that puts R2 before R10, as people count."""
    return [
        (part.isdecimal(), int(part) if part.isdecimal() else 0, part)
        for part in re.split(r"(\d+)", name)
    ]


def listed(items: Sequence[str]) -> str:
    """The items as a person would say them."""
    *others, last = items or [""]
    return f"{', '.join(others)} and {last}" if others else last


def shortened(names: Sequence[str]) -> str:
    """The first three names and how many more there are."""
    return f"{', '.join(names[:3])} and {len(names) - 3} more" if len(names) > 3 else listed(names)


def _beyond(last: int, leads: Collection[str]) -> list[str]:
    """The leads of a package that is too large for a part whose last pin is this one.

    KiCad's symbols for a few chips leave out one or two leads at the end that lead nowhere, but
    not in small packages.
    """
    more = [lead for lead in leads if int(lead) > last]
    return more if len(more) > _MOST_LEFT_OUT or len(leads) <= _FEW_LEADS else []


def _drawn(pair: Pair) -> list[Pad]:
    """The pads as the library has them or, if it isn't here, the board."""
    text = pair.module if pair.module is not None else next(iter(pair.made), None)
    return [] if text is None else read_pads(text)


def _next(name: str) -> str | None:
    counted = re.fullmatch(r"(.*?)(\d+)", name)
    return f"{counted[1]}{int(counted[2]) + 1}" if counted else None


def in_rows(names: Iterable[str]) -> str:
    """All of the names in order. Three or more in a row are written as 1-6 or A1-A6."""
    runs: list[list[str]] = []
    for name in sorted(names, key=number_order):
        if runs and _next(runs[-1][-1]) == name:
            runs[-1].append(name)
        else:
            runs.append([name])
    return listed(
        [part for run in runs for part in (run if len(run) < 3 else [f"{run[0]}-{run[-1]}"])]
    )


def numbered(noun: str, names: Collection[str]) -> str:
    """The numbers in order, after what they are."""
    return f"{noun}{'s' if len(names) > 1 else ''} {in_rows(names)}"


def lost_wires(symbol: str, library: str, pins: Collection[str], lost: LostPins) -> str:
    """What an update from the library would do to these pins.

    A pin that is elsewhere there may still end on its wire, which kt doesn't follow.
    """
    whose, where, told = f" of {symbol}", f" in {library}", []
    for group, what in (
        (lost.moved, "at another place"),
        (lost.closed, "of the type Unconnected"),
        (lost.gone, "missing"),
    ):
        if here := [pin for pin in sorted(pins, key=number_order) if pin in group]:
            be = "is" if len(here) == 1 else "are"
            told.append(f"{numbered('pin', here)}{whose} {be} {what}{where}")
            whose = where = ""
    sure = "would" if any(pin in {*lost.closed, *lost.gone} for pin in pins) else "could"
    return f"{listed(told)}, so an update {sure} disconnect {'it' if len(pins) == 1 else 'them'}"


def _of_symbol(pins: Sequence[str], pair: Pair) -> str:
    """The start of a sentence about what some pins of the symbol have."""
    return f"{numbered('pin', pins)} of {pair.symbol} {'has' if len(pins) == 1 else 'have'}"


def _left_for(pair: Pair, pads: Collection[str], lost: Iterable[str]) -> list[str]:
    """The pads without a pin that these pins can be meant for.

    One that only holds the part is for the metal around it.
    """
    left = pads_left_over(pair.pins, pads)
    if all(is_shell(pin, pair.pins[pin]) for pin in lost):
        return left
    return [pad for pad in left if not is_mounting_pad(pad)]


def _beside(pair: Pair, pads: Collection[str], lost: Collection[str]) -> str:
    """The pads that have no pin, if they are few enough to be the ones that are meant."""
    left = _left_for(pair, pads, lost) or [
        pad for pad in pads if pad not in pair.pins and not is_mounting_pad(pad)
    ]
    if not 0 < len(left) <= _MOST_LEFT_OVER:
        return ""
    return f", where {numbered('pad', left)} {'is' if len(left) == 1 else 'are'} left over"


def pins_in_words(pins: Sequence[tuple[str, str, str]], place: str) -> str:
    """The first pins with both of their names, and the numbers of the others."""
    told = [f"pin {number} ({name}) is {right or 'without a name'}" for number, name, right in pins]
    if len(pins) <= _MOST_SPELLED_OUT + 1:
        return f"{listed(told)} {place}"
    others = numbered("pin", [number for number, _name, _right in pins[_MOST_SPELLED_OUT:]])
    return f"{listed(told[:_MOST_SPELLED_OUT])} {place}, and {others} differ too"


def _off(noun: str, pads: Sequence[tuple[str, float]]) -> str:
    names = [name for name, _distance in pads]
    farthest = max(distance for _name, distance in pads)
    return (
        f"{numbered(noun, names)} {'is' if len(names) == 1 else 'are up to'} {farthest:.2f} mm off"
    )


def pads_in_words(found: PadDifferences) -> str:
    """How the pads of one footprint differ from those of another."""
    if found.mirrored:
        return "it is a mirror image of it, as if drawn from below"
    parts = []
    for names, one, many in (
        (found.missing, "is missing", "are missing"),
        (found.extra, "is extra", "are extra"),
        (found.no_hole, "has no hole that fits the pin", "have no holes that fit the pins"),
        (found.small, "is less than half as long or wide", "are less than half as long or wide"),
        (found.bare, "has no copper under one of its leads", "have no copper under some leads"),
    ):
        if names:
            parts.append(f"{numbered('pad', names)} {one if len(names) == 1 else many}")
    if found.moved or found.askew:
        parts.append(_off("pad", found.moved + found.askew))
    return ", ".join(parts)


def _kicad_pads(file: Path) -> list[Pad] | None:
    """The pads of a footprint from KiCad's own folder, or None if its file is damaged."""
    try:
        return read_pads(read_utf8(file))
    except (OSError, ValueError):
        return None


class Matcher:
    """The checks for one project, with KiCad's own footprints to compare against."""

    def __init__(self, setup: KicadSetup) -> None:
        self.setup = setup
        major = setup.version.major
        self._stock = stock_libraries(major) or stock_libraries(OLDEST_SUPPORTED)
        folder = setup.lookup(f"KICAD{major}_FOOTPRINT_DIR")
        self._folder = Path(folder) if folder and Path(folder).is_dir() else None

    def _file(self, package: FootprintId) -> Path | None:
        if self._folder is None:
            return None
        path = self._folder / f"{package.library}.pretty" / f"{package.name}.kicad_mod"
        return path if path.is_file() else None

    def _counts_clockwise(self, name: str) -> bool:
        """Whether KiCad has a footprint of this name that is numbered clockwise as well.

        A copy of it may be in any library. Without KiCad's own file, the name has to do.
        """
        folders = self._folder.iterdir() if self._folder is not None else ()
        files = [file for folder in folders if (file := folder / f"{name}.kicad_mod").is_file()]
        if files:
            return any(is_flat_and_clockwise(_kicad_pads(file) or ()) for file in files)
        return self._stock is not None and self._stock.has_part("footprints", name)

    def knows(self, package: FootprintId) -> bool:
        """Whether KiCad ships this footprint, here or in another of its releases."""
        if self._file(package) is not None:
            return True
        stock = self._stock
        return stock is not None and (
            stock.releases_with("footprints", package.library, package.name) is not None
        )

    def check(self, pair: Pair, references: Sequence[str]) -> Iterator[Problem]:
        """Everything that doesn't match, the footprint's own mistakes first."""
        module, datasheet = pair.module, pair.datasheet
        wrong = self.wrong_order(pair.pins, pair.footprint) if datasheet is None else None
        if wrong:
            yield self._other_order(pair, wrong)
        for level, code, message in self._pads(pair, references):
            if not wrong or code != "pad-without-pin":
                yield level, code, message
        yield from self._reversed_diode(pair)
        if datasheet is not None:
            yield from self._pins(pair, datasheet)
        if datasheet is not None and datasheet.package is not None:
            yield from self._package(pair, datasheet, datasheet.package)
        elif module is not None and any(map(is_chip_or_transistor, references)):
            yield from self._mirrored(pair, module)

    def _other_order(self, pair: Pair, wrong: str) -> Problem:
        if pair.wired_to_fit:
            return (
                "question",
                "wrong-pin-order",
                f"{pair.symbol} {wrong}. The wires fit the package. Are only the names in the "
                "drawing wrong?",
            )
        what = f"{pair.symbol} is a symbol for another package. It {wrong}"
        if better := self._fitting_symbol(pair):
            what += f". KiCad's {better} fits"
        return "error", "wrong-pin-order", what

    def wrong_order(self, pins: Mapping[str, str], footprint: FootprintId) -> str | None:
        """What is wrong if the pins have the order of another package.

        Only the pads of a footprint that KiCad ships are sure to be numbered as usual.
        """
        original = self.original(footprint)
        return wrong_order(pins, original.name) if self.knows(original) else None

    def _fitting_symbol(self, pair: Pair) -> str | None:
        """One of KiCad's own symbols to take instead, if it has one."""
        pads = pair.placed or (pad_names(read_footprint(pair.module)) if pair.module else ())
        package = self.original(pair.footprint).name
        name = fitting_symbol(pair.symbol.rpartition(":")[2], package, has_tab="4" in pads)
        has_it = name and self._stock is not None and self._stock.has_part("symbols", name)
        return name if has_it else None

    def _ships(self, footprint: FootprintId, *libraries: str) -> bool:
        """Whether KiCad has a footprint of this name in one of these libraries."""
        return any(self.knows(FootprintId(library, footprint.name)) for library in libraries)

    def _pads(self, pair: Pair, references: Sequence[str]) -> Iterator[Problem]:
        """Pins and pads that don't meet on the board or, before it is there, in the library.

        The board has its own copy of each footprint, and that copy is what gets made. The
        library may have changed since then.
        """
        drawn = None if pair.module is None else pad_names(read_footprint(pair.module))
        pads = drawn if pair.placed is None else pair.placed
        if pads is None:
            return
        wired = [number for number in pair.pins if number not in pair.unconnected]
        missing = [number for number in wired if number not in pads]
        if not any(map(is_active, references)):
            missing = [number for number in missing if not is_mounting_pad(number)]
        if all(map(_CONNECTOR.match, references)) and len(set(pair.pins.values())) > 1:
            reached = {pair.pins[number] for number in wired if number in pads} - {""}
            missing = [number for number in missing if pair.pins[number] not in reached]
        by_hand = {pin: pad for pin, pad in pair.by_hand if pin in missing}
        if by_hand:
            yield self._joined_by_hand(pair, by_hand, drawn or ())
        missing = self._needed(pair, pads, drawn or (), [n for n in missing if n not in by_hand])
        if missing:
            asked = list(self._doubtful(pair, pads, missing))
            asked = asked or list(self._left_out(pair, references, pads, missing))
            yield from asked or self._without_pad(pair, pads, missing, drawn or ())
        gone = [] if drawn is None else [n for n in wired if n in pads and n not in drawn]
        if gone:
            yield (
                "note",
                "footprint-changed",
                f"{_of_symbol(gone, pair)} a pad on the board, but the library's version of "
                f"{pair.footprint} has none, so updating the footprint would disconnect "
                f"{'it' if len(gone) == 1 else 'them'}",
            )
        if not (missing or pair.shipped) and _needs_every_pad(pair, references):
            yield from self._unused_pads(pair, references, pads)

    def _joined_by_hand(
        self, pair: Pair, pads: Mapping[str, str], drawn: Collection[str]
    ) -> Problem:
        """Pins that are connected all the same, because another pad on the board has their net.

        ``drawn`` has the pads of the library's version. If the pins are among them, the board just
        has an older one.
        """
        named = {pad for pad in pads.values() if pad}
        where = numbered("pad", named) if named else "a pad without a number"
        one = len(pads) == 1
        has = f"{where} {'has' if len(named) < 2 else 'have'} the {'net' if one else 'nets'}"
        what = f"{_of_symbol(list(pads), pair)} no pad on"
        if set(pads).issubset(drawn):
            what += (
                f" the board's copy of {pair.footprint}, where {has}. The library's version has "
                f"{'it' if one else 'them'}, so an update from the schematic should replace the "
                "footprint, too"
            )
        else:
            what += (
                f" {pair.footprint}. On the board, {has} instead, which an update from the "
                "schematic would take away"
            )
        return "note", "pin-pad-mismatch", what

    def _needed(
        self, pair: Pair, pads: Collection[str], drawn: Collection[str], missing: list[str]
    ) -> list[str]:
        """Those of the pins that have something to lose. ``drawn`` are the library's own pads.

        While nobody has connected a part, a footprint with enough pads that has most of the
        numbers is good enough. A footprint without any pad left over has none for the metal of a
        plug, because the plug has none, or somebody has taken it away on purpose. A tab for the
        ground is the thermal pad as well.
        """
        if pair.idle and len(missing) < len(pair.pins) <= len(pads):
            return []
        if self._has_a_tab_for_ground(pair):
            met = {pin for pin in pair.reached if is_thermal_pad(pair.pins[pin])}
            missing = [pin for pin in missing if pin not in met]
        if pads_left_over(pair.pins, pads):
            return missing
        lugs = {_GROUND_LUG} & pair.reached
        return [
            pin
            for pin in missing
            if pin in drawn or not (pin in lugs or is_shell(pin, pair.pins[pin]))
        ]

    def _has_a_tab_for_ground(self, pair: Pair) -> bool:
        drawn = pair.made if pair.module is None else (pair.module,)
        tabs = {tab(read_pads(text)) for text in drawn}
        return any(name is not None and is_ground(pair.pins.get(name, "")) for name in tabs)

    def _left_out(
        self, pair: Pair, references: Sequence[str], pads: Collection[str], missing: Sequence[str]
    ) -> Iterator[Problem]:
        """A question about contacts that the board may not need, because no connection gets lost.

        Nothing there is connected to them, or every net of theirs still reaches the part. The
        other contact can also be a part of its own, as on a key that is one spring on one pad. A
        row of contacts that is too short is too small, and a pad that is left over says that the
        numbers differ. A pin that is used can be meant for any such pad. The metal of a plug may
        stay open. And who takes a chip's symbol for another part doesn't need all of its pins.
        """
        used = [pin for pin in missing if pin not in pair.unused]
        contacts = [pin for pin in missing if not is_shell(pin, pair.pins[pin])]
        if _left_for(pair, pads, used) if used else numbers_differ(pair.pins, pads, contacts):
            return
        what = f"{_of_symbol(missing, pair)} no pad on {pair.footprint}"
        is_chip = any(map(is_active, references))
        if pair.reached.issuperset(used):
            if is_chip:
                is_borrowed = pair.borrowed and not used
                may_be = is_borrowed or not self._has_every_lead(pair.footprint)
            else:
                is_row = _ROW_OF_CONTACTS.search(pair.symbol) is not None
                may_be = not is_row or all(is_left_out(pin, pads) for pin in used)
            if may_be:
                them = "it" if len(missing) == 1 else "them"
                reason = "no connection gets lost without" if used else _NOTHING_LEADS_TO
                yield (
                    "question",
                    "pin-pad-mismatch",
                    f"{what}, but {reason} {them}. Does the part need {them}?",
                )
        elif len(pads) == 1 and not is_chip:
            yield (
                "question",
                "pin-pad-mismatch",
                f"{what}, which has only one. Is the other contact a part of its own?",
            )

    def _has_every_lead(self, footprint: FootprintId) -> bool:
        """Whether it is a package of KiCad's own. Its modules may lack a contact, or call it B+."""
        original = self.original(footprint)
        return original.library not in _MODULES and self.knows(original)

    def _without_pad(
        self,
        pair: Pair,
        pads: Collection[str],
        missing: Sequence[str],
        drawn: Collection[str],
    ) -> Iterator[Problem]:
        """The pins that can't be connected. ``drawn`` has the pads of the library's version."""
        lost = [number for number in missing if number not in drawn]
        outdated = [number for number in missing if number in drawn]
        if lost:
            yield (
                "error",
                "pin-pad-mismatch",
                f"{_of_symbol(lost, pair)} no pad on {pair.footprint}{_beside(pair, pads, lost)}",
            )
        if outdated:
            yield (
                "error",
                "pin-pad-mismatch",
                f"{_of_symbol(outdated, pair)} no pad on the board's copy of {pair.footprint}, "
                "but the library's version has it, so the board may be out of date",
            )

    def _doubtful(
        self, pair: Pair, pads: Collection[str], missing: Sequence[str]
    ) -> Iterator[Problem]:
        """Pins that the part may not need, if that goes for all that have no pad.

        A module often has one contact for several pins of its chip, and the same chip can come
        in a package without a thermal pad. Pins that all have the same name say nothing.
        """
        reached = {name for number, name in pair.pins.items() if number in pads}
        reached = reached if len(set(pair.pins.values())) > 1 else set()
        again = [
            n for n in missing if pair.pins[n] in reached and _HAS_A_LETTER.search(pair.pins[n])
        ]
        thermal = [n for n in missing if n not in again and is_thermal_pad(pair.pins[n])]
        if len(again) + len(thermal) < len(missing):
            return
        if again:
            one = "another pin with the same name has"
            twins = one if len(again) == 1 else "others with the same names have"
            yield (
                "question",
                "pin-pad-mismatch",
                f"{_of_symbol(again, pair)} no pad on {pair.footprint}, but "
                f"{twins} one. Does the part need them all?",
            )
        if thermal:
            yield (
                "question",
                "pin-pad-mismatch",
                f"{numbered('pin', thermal)} of {pair.symbol} is a thermal pad, but the footprint "
                f"{pair.footprint.name} has none. Is it the right package?",
            )

    def _unused_pads(
        self, pair: Pair, references: Iterable[str], pads: Iterable[str]
    ) -> Iterator[Problem]:
        """The pads after the last pin.

        A pad between the others that has no pin is nearly always one that leads nowhere in the
        chip, and the symbol leaves it out. So is one for which KiCad's symbol of the same part has
        no pin either, unless the package has more leads than the part. A pad for cooling is only
        worth a look if KiCad's symbol has a pin for it, or if nothing else is a ground. Whoever
        draws a footprint knows which pads the part has, so there only the leads of a chip count.
        What the datasheet file says about a pad comes from ``_pins``.
        """
        known = pair.datasheet.pins if pair.datasheet is not None else {}
        last = max((int(number) for number in pair.pins if number.isdecimal()), default=0)
        drawn = _drawn(pair)
        middle, large = thermal_pad(drawn), tab(drawn)
        if self.knows(self.original(pair.footprint)):
            cooling = {large} - {middle}
            if any(map(is_ground, pair.pins.values())):
                cooling.add(middle)
            leads = {pad for pad in pads if pad.isdecimal()} - {middle, large}
            unused = [
                pad
                for pad in pads
                if (pad == middle or (pad.isdecimal() and int(pad) > last))
                and (
                    pad not in cooling
                    if pair.kicads is None
                    else pad in pair.kicads.connected or pad in _beyond(pair.kicads.last, leads)
                )
            ]
        elif all(map(is_chip_or_transistor, references)):
            flat = {pad.name for pad in drawn if pad.name.isdecimal() and not pad.hole}
            more = _beyond(last, flat - {middle, large})
            unused = [pad for pad in pads if pad in more]
        else:
            unused = []
        unused = [
            pad
            for pad in unused
            if pad not in pair.pins and pad not in known and not is_mounting_pad(pad)
        ]
        if not pair.pins or not unused:
            return
        lacks = f"{pair.symbol} has no pin for"
        if unused == [middle]:
            yield (
                "question",
                "pad-without-pin",
                f"{lacks} pad {middle}, the thermal pad of {pair.footprint.name}, so nothing "
                "connects there. Does the datasheet want it connected?",
            )
        else:
            yield (
                "question",
                "pad-without-pin",
                f"{lacks} {numbered('pad', unused)} of {pair.footprint.name}. Does the datasheet "
                "say NC there, or is it another package?",
            )

    def _may_turn_around(self, pair: Pair) -> bool:
        is_against_kicad = pair.anode_first and not pair.both_ways
        return is_against_kicad and self._ships(pair.footprint, *_DIODE_LIBRARIES)

    def turns_around(self, pair: Pair) -> bool:
        """Whether a diode is fitted the other way round than its symbol has it."""
        return self._may_turn_around(pair) and self._is_kicads_diode(pair) and not pair.redrawn

    def _reversed_diode(self, pair: Pair) -> Iterator[Problem]:
        """A diode that would be fitted backwards. Two mistakes can also make it right again."""
        if not self._may_turn_around(pair):
            return
        anode, pad = f"pin 1 of {pair.symbol} is the anode", f"pad 1 of {pair.footprint.name}"
        if not self.turns_around(pair):
            yield (
                "question",
                "reversed-diode",
                f"{anode}, but in KiCad's own {pair.footprint.name} pad 1 is the cathode. Which "
                "pad has the mark in this one?",
            )
        elif pair.suits_other_way:
            yield (
                "question",
                "reversed-diode",
                f"{anode}, but {pad} is the cathode. Its connections suit the footprint, so is "
                "only the symbol wrong?",
            )
        else:
            yield (
                "error",
                "reversed-diode",
                f"{anode}, but {pad} is the cathode, so the diode would be fitted backwards",
            )

    def _mirrored(self, pair: Pair, module: str) -> Iterator[Problem]:
        """A footprint for soldering on the surface. A module on pins counts as its maker likes."""
        if not is_flat_and_clockwise(read_pads(module)) or is_reversible(module):
            return
        footprint = read_footprint(module)
        words = [footprint.value_of(head) or "" for head in ("descr", "tags")]
        says_so = _SAYS_CLOCKWISE.search(" ".join([pair.footprint.name, *words]))
        if not says_so and not self._counts_clockwise(pair.footprint.name):
            yield (
                "question",
                "mirrored-footprint",
                f"the pads of {pair.footprint.name} are numbered clockwise, and nearly every chip "
                "counts the other way. Was it drawn from below?",
            )

    def _pins(self, pair: Pair, datasheet: Datasheet) -> Iterator[Problem]:
        found = compare_pins(pair.pins, datasheet.pins)
        if found.missing or found.extra:
            parts = [
                f"{numbered('pin', numbers)} {'is' if len(numbers) == 1 else 'are'} only in {place}"
                for numbers, place in (
                    (found.missing, datasheet.shown),
                    (found.extra, f"the symbol {pair.symbol}"),
                )
                if numbers
            ]
            yield "error", "datasheet-pin-mismatch", ", ".join(parts)
        if found.swapped:
            yield (
                "error",
                "swapped-pins",
                f"the symbol {pair.symbol} has the wrong pins: "
                f"{pins_in_words(found.swapped, f'in {datasheet.shown}')}",
            )
        if found.renamed:
            yield (
                "warning",
                "pin-name-differs",
                f"the symbol {pair.symbol} has other names than {datasheet.shown}: "
                f"{pins_in_words(found.renamed, 'there')}; check that they mean the same",
            )
        if found.unnamed:
            yield (
                "warning",
                "pin-name-differs",
                f"the symbol {pair.symbol} has no names for {numbered('pin', found.unnamed)}, so "
                f"they can't be compared with {datasheet.shown}",
            )

    def _package(self, pair: Pair, datasheet: Datasheet, package: FootprintId) -> Iterator[Problem]:
        """The pads that get made, against the package that the datasheet names.

        That is the board's own copy. The library counts while there is none.
        """
        library = () if pair.module is None else (pair.module,)
        if not (pair.made or library):
            return
        file = self._file(package)
        wanted = _kicad_pads(file) if file is not None else None
        if wanted is None:
            if self.original(pair.footprint) != package:
                reason = (
                    "this computer doesn't have KiCad's own footprint"
                    if file is None
                    else f"KiCad's own file {file} is damaged"
                )
                yield (
                    "warning",
                    "package-not-compared",
                    f"{pair.footprint.name} was not compared with {package.name}, because {reason}",
                )
            return

        def differences(modules: Iterable[str]) -> PadDifferences:
            found = [compare_pads(read_pads(module), wanted) for module in modules]
            worst = PadDifferences()
            return max(found, key=lambda item: (item.wrong, item.doubtful), default=worst)

        found, name = differences(pair.made or library), pair.footprint.name
        in_library = differences(library) if pair.made else found
        if pair.made and not in_library and library:
            name = f"the board's copy of {name}"
        if found.wrong:
            yield (
                "error",
                "package-mismatch",
                f"{name} isn't {package.name}, the package in {datasheet.shown}: "
                f"{pads_in_words(found)}",
            )
        elif found:
            yield (
                "warning",
                "package-differs",
                f"{name} is drawn differently from {package.name}, the package in "
                f"{datasheet.shown}: {pads_in_words(found)}; check that the leads land on the pads",
            )
        elif in_library.wrong:
            yield (
                "warning",
                "package-differs",
                f"{name} fits on the board, but the library's version isn't {package.name}, the "
                f"package in {datasheet.shown}: {pads_in_words(in_library)}; updating the "
                "footprint would bring that",
            )

    def _is_kicads_diode(self, pair: Pair) -> bool:
        """Whether KiCad drew this footprint. A copy in another library keeps its description."""
        if self.knows(self.original(pair.footprint)):
            return True
        if pair.module is None:
            return False
        described = read_footprint(pair.module).value_of("descr")
        kicads = self.kicads_diode(pair.footprint.name)
        return bool(described and kicads) and read_footprint(kicads).value_of("descr") == described

    def kicads_diode(self, name: str) -> str:
        """KiCad's own footprint for a diode or LED, or nothing if this computer has none."""
        for library in _DIODE_LIBRARIES:
            file = self._file(FootprintId(library, name))
            if file is not None:
                with suppress(OSError, ValueError):
                    return read_utf8(file)
        return ""

    def original(self, footprint: FootprintId) -> FootprintId:
        """The footprint of KiCad's that kt has copied, or else the footprint itself."""
        return FootprintId(self.setup.kicads_name(footprint.library), footprint.name)
