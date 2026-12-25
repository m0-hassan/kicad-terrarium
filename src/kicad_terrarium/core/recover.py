"""Take a part that no library here has from the project's own copies.

KiCad keeps a complete copy of every used symbol in its sheet, and of every footprint on the
board. It draws and makes the design from these copies. So they are what the design really
uses, even if KiCad has renamed the part since or its library is on another computer.

Copies of one part can differ, because somebody edited a placement, or the library changed in
between. Then the version counts that most placements have. For a symbol it also has to connect
every placed unit as that unit's own copy does, so that no wire can miss its pin later.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from types import MappingProxyType

from kicad_terrarium.core.discover import (
    FIRST_LITERAL_TILDE,
    Places,
    cached_symbols,
    file_version,
    lib_id_word,
    placed_number,
    placed_symbols,
    read_schematic,
    symbol_name,
)
from kicad_terrarium.core.extract import SymbolDefinition
from kicad_terrarium.core.fingerprints import (
    LostPins,
    connections,
    disconnected,
    footprint_fingerprint,
    placed_fingerprint,
    symbol_fingerprint,
)
from kicad_terrarium.core.footprints import (
    board_footprints,
    linked_copies,
    pad_names,
    placed_reference,
    read_board,
    read_footprint,
)
from kicad_terrarium.core.formats import BOARD_VERSIONS, check_part, library_version_for
from kicad_terrarium.core.matching import number_order, shortened
from kicad_terrarium.core.measures import NUMBER
from kicad_terrarium.core.models import PlacedSymbol
from kicad_terrarium.core.overlay import Drift, compare_versions
from kicad_terrarium.core.placement import (
    IDENTIFIERS,
    LIBRARY_FIELDS,
    OF_ONE_PART,
    OF_THE_PLACEMENT,
    OF_THE_SCHEMATIC,
    BoardFacts,
    PlacedFootprint,
    PlacementError,
    board_facts,
    one_level_out,
)
from kicad_terrarium.core.sexpr import (
    Node,
    SExprError,
    apply_replacements,
    parse,
    simple_forms,
)

_FORMAT_OF_KICAD_6 = 20211014
_STYLES = ("body_style", "convert")
_WITH_IDENTIFIERS = IDENTIFIERS | {"id", "members"}
_NOT_TURNED = "(angle 0.0)"
_SIMPLE_FORMS_OF_ONE_PART = re.compile(simple_forms(*sorted(OF_ONE_PART | IDENTIFIERS)))
_PLACE = re.compile(r"\(at\s+[^\s()]+\s+[^\s()]+\s*(?P<angle>[^()]*)\)")
_EXPORT = (
    "In KiCad, save the footprints of the board with File > Export > Footprints... to a new "
    "library that has the missing name, and seal again"
)


class RecoveryError(ValueError):
    """The project has copies of a part, but kt can't make one library part of them."""


@dataclass
class _SheetCopy:
    """One copy of a symbol in a sheet, and the references of the parts that use it.

    ``name`` is the library's name for the symbol, as the sheet writes it. ``placed`` has the
    units that these parts use, each with its body style.
    """

    sheet: Path
    symbol: Node
    name: str
    parts: list[PlacedSymbol] = field(default_factory=list)
    placed: set[tuple[int, int]] = field(default_factory=set)


@dataclass
class _Version:
    """A symbol as a library would have it, and what uses the copies that become this one.

    ``pins`` says for each unit that is placed anywhere how it would connect.
    """

    definition: SymbolDefinition
    parts: list[PlacedSymbol] = field(default_factory=list)
    placed: set[tuple[int, int]] = field(default_factory=set)
    pins: dict[tuple[int, int], str] = field(default_factory=dict)

    def fits(self, versions: Iterable[_Version]) -> bool:
        """Whether every placed unit would connect as it does now."""
        return all(
            self.pins[unit] == version.pins[unit] for version in versions for unit in version.placed
        )


@dataclass(frozen=True)
class Outdated:
    """Parts whose symbol has other pins in its library than in the design.

    An update from the library would disconnect the ``pins``. ``parts`` has the references, each
    with its sheet.
    """

    parts: dict[str, Path]
    pins: LostPins


class SymbolCopies:
    """The copies of library symbols that a project's sheets keep."""

    def __init__(self, sheets: Mapping[Path, str], places: Places = MappingProxyType({})) -> None:
        self.sheets, self.places = sheets, places

    @cached_property
    def _used(self) -> dict[str, list[_SheetCopy]]:
        """The copies that parts really use, by the library symbol they were made from."""
        found: dict[str, dict[tuple[Path, str], _SheetCopy]] = {}
        for sheet, text in self.sheets.items():
            copies = dict(cached_symbols(text))
            placements = read_schematic(text).all("symbol")
            parts = placed_symbols(text, self.places.get(sheet, ()))
            for placement, part in zip(placements, parts, strict=True):
                symbol = copies.get(part.definition)
                if symbol is not None:
                    name = lib_id_word(placement).text.partition(":")[2]
                    copy = found.setdefault(str(part.symbol_id), {}).setdefault(
                        (sheet, part.definition), _SheetCopy(sheet, symbol, name)
                    )
                    copy.parts.append(part)
                    copy.placed.add((part.unit, placed_number(placement, *_STYLES)))
        return {symbol: list(copies.values()) for symbol, copies in found.items()}

    def __iter__(self) -> Iterator[str]:
        """The IDs of the library symbols that parts use."""
        return iter(self._used)

    def _block(self, copy: _SheetCopy) -> str:
        return self.sheets[copy.sheet][copy.symbol.start : copy.symbol.end]

    def blocks(self, symbol: str) -> list[str]:
        """The text of each version of a library symbol that parts use."""
        return [self._block(copy) for copy in self._used.get(symbol, [])]

    def fingerprints(self, symbol: str) -> set[str]:
        """The pins of each version of a library symbol that parts use."""
        return {symbol_fingerprint([self._block(copy)]) for copy in self._used.get(symbol, [])}

    def outdated(self, symbols: Iterable[str], library: Collection[str]) -> Outdated | None:
        """The parts that an update from the library would disconnect, or None if it's harmless.

        ``symbols`` are the IDs of one symbol, and ``library`` is its definition there with all
        of its parents.
        """
        pins = LostPins()
        copies: list[_SheetCopy] = []
        for copy in (copy for symbol in symbols for copy in self._used.get(symbol, [])):
            if lost := disconnected(self._block(copy), library, copy.placed):
                copies.append(copy)
                pins.add(lost)
        if not copies:
            return None
        parts = {part.reference: copy.sheet for copy in copies for part in copy.parts}
        return Outdated({part: parts[part] for part in sorted(parts, key=number_order)}, pins)

    def library_part(self, symbols: Collection[str]) -> SymbolDefinition | None:
        """The symbol the way a library would have it, or None if no sheet has a copy.

        ``symbols`` are its IDs. It has several if the project took it from several libraries.
        """
        versions: dict[str, _Version] = {}
        for copy in (copy for symbol in sorted(symbols) for copy in self._used.get(symbol, [])):
            made = self._definition(copy)
            version = versions.setdefault(made.block.replace("\r\n", "\n"), _Version(made))
            version.definition = max(version.definition, made, key=lambda item: int(item.version))
            version.parts += copy.parts
            version.placed |= copy.placed
        if not versions:
            return None
        units = sorted({unit for version in versions.values() for unit in version.placed})
        for block, version in versions.items():
            version.pins = dict(zip(units, connections(block, units), strict=True))
        fitting = [version for version in versions.values() if version.fits(versions.values())]
        if not fitting:
            several = len({unit for unit, _style in units}) > 1
            users: dict[tuple[str, ...], list[str]] = {}
            for version in versions.values():
                users.setdefault(tuple(version.pins.values()), []).extend(
                    part.reference + (_letters(part.unit) if several else "")
                    for part in version.parts
                )
            groups = sorted(users.values(), key=len, reverse=True)
            named = (sorted(set(parts), key=number_order) for parts in groups)
            raise RecoveryError(
                "the sheets have versions of it with different pins, "
                f"{', '.join(f'one for {shortened(parts)}' for parts in named)}. In KiCad, choose "
                "Edit with Symbol Editor on a part that has the right one, save that to a library "
                "with File > Save Copy As..., give it to all of them with Edit > Change "
                "Symbols..., and seal again"
            )
        best = max(fitting, key=lambda item: (len(item.parts), int(item.definition.version)))
        return best.definition

    def _definition(self, copy: _SheetCopy) -> SymbolDefinition:
        """A copy without the library in its name, and without the number of an edited one.

        The name of every unit starts with that of its symbol, and some releases of KiCad gave the
        number to the value too. Older formats write "~" for an empty value, which would become a
        real one beside symbols from a newer library.
        """
        text = self.sheets[copy.sheet]
        version = file_version(read_schematic(text))
        block = text[copy.symbol.start : copy.symbol.end]
        root = parse(block, "symbol")
        title = root.words[0]
        before = title.text.partition(":")[2] or title.text
        edits = [title.replaced_by(copy.name)]
        if before != copy.name:
            for unit in root.all("symbol"):
                word = unit.words[0]
                if word.text.startswith(f"{before}_"):
                    edits.append(word.replaced_by(copy.name + word.text[len(before) :]))
            for item in root.all("property"):
                if [word.text for word in item.words[:2]] == ["Value", symbol_name(before)]:
                    edits.append(item.words[1].replaced_by(symbol_name(copy.name)))
        if 0 < version < FIRST_LITERAL_TILDE:
            for form in root.walk():
                if form.head in {"name", "number", "property"}:
                    edits += [word.replaced_by("") for word in form.words if word.text == "~"]
        block = one_level_out(apply_replacements(block, edits))
        return SymbolDefinition(block, str(library_version_for(version)), copy.sheet)


def _letters(unit: int) -> str:
    """How KiCad writes the number of a unit: A to Z, then AA."""
    letters = ""
    while unit > 0:
        unit, place = divmod(unit - 1, 26)
        letters = chr(ord("A") + place) + letters
    return letters


def _plain(form: Node, *, upright: bool = False) -> str:
    """A form without identifiers and rounding errors, to compare copies of one footprint.

    An angle of 0 can also be left out. KiCad turns a text around to keep it readable, which
    ``upright`` ignores.
    """
    words = [
        repr(round(float(word.text), 4) + 0.0)
        if NUMBER.fullmatch(word.text) and not word.quoted
        else word.text
        for word in form.words
    ]
    if form.head in {"chamfer", "layers"}:
        words.sort()
    if form.head == "at" and len(words) > 2 and NUMBER.fullmatch(words[2]):
        angle = float(words[2]) % (180 if upright else 360)
        words[2:3] = [repr(angle)] if angle else []
    kept = (child for child in form.children if child.head not in _WITH_IDENTIFIERS)
    parts = (_plain(item, upright=upright) for item in kept)
    return f"({' '.join([form.head, *words, *(part for part in parts if part != _NOT_TURNED)])})"


@dataclass(frozen=True)
class _Twins:
    """Placements that look the same, and the one of them that kt turns into a library part.

    ``shares`` says how many placements have its pads, its drawing, and its texts.
    """

    placed: PlacedFootprint
    reference: str
    shares: tuple[int, int, int]

    @property
    def effort(self) -> tuple[bool, bool, bool, object]:
        """How much there is to undo. The less, the closer is the result to the original."""
        turned = self.placed.turned % 360
        return self.placed.flipped, turned != 0, turned % 90 != 0, number_order(self.reference)


class _BoardCopy:
    """The library part made from one placement, with the ``shares`` of its twins."""

    def __init__(self, text: str, shares: tuple[int, int, int]) -> None:
        self.text = text
        self.shares = shares

    @cached_property
    def traits(self) -> tuple[str, str, str]:
        """Its pads, its drawing and its texts, the same for every copy that has the same ones."""
        pads, drawing, texts = [], [], []
        for form in parse(self.text, "footprint", everything=True).children:
            if form.head == "pad":
                pads.append(_plain(form))
            elif form.head in {"fp_text", "property"}:
                texts.append(_plain(form, upright=True))
            else:
                drawing.append(_plain(form))
        return "\n".join(sorted(pads)), "\n".join(sorted(drawing)), "\n".join(sorted(texts))


def _most_common(copies: list[_BoardCopy]) -> _BoardCopy:
    """The first copy of the version that most placements have, above all of its pads."""
    for index in range(3):
        if len(copies) == 1:
            break
        counts: Counter[str] = Counter()
        for copy in copies:
            counts[copy.traits[index]] += copy.shares[index]
        [(most, _count)] = counts.most_common(1)
        copies = [copy for copy in copies if copy.traits[index] == most]
    return copies[0]


class FootprintCopies:
    """The copies of library footprints on a project's board, if it has one."""

    def __init__(self, board: str | None) -> None:
        self.board = board or ""

    @cached_property
    def _placed(self) -> dict[str, list[Node]]:
        """Every footprint on the board, by the ID of the library part."""
        found: dict[str, list[Node]] = {}
        for item in board_footprints(read_board(self.board)) if self.board else ():
            found.setdefault(item.text() or "", []).append(item)
        return found

    @cached_property
    def _facts(self) -> BoardFacts:
        """What a footprint has to know of its board, once kt is sure to understand the format."""
        facts = board_facts(self.board)
        if facts.version < _FORMAT_OF_KICAD_6:
            raise RecoveryError(
                "kt can't take it from a board that was saved before KiCad 6. Open the board in "
                "KiCad, save it, and seal again"
            )
        if facts.version > BOARD_VERSIONS[11]:
            raise RecoveryError(
                f"kt can't take it from a board of a newer KiCad than 11. {_EXPORT}"
            )
        return facts

    def _look(self, footprint: Node) -> tuple[str, str]:
        """What a placement looks like, and its texts without what the fields say.

        Both are only the same if nothing but the position, the nets and the part differs.
        Most parts on a board have many such twins, and only one of them has to be converted.
        The footprint's own angle has to be the same too, because those of its pads include it.
        """
        attributes: list[str] = []
        texts: list[str] = []
        others: list[Node] = []
        for form in footprint.children:
            if form.head == "attr":
                words = (word.text for word in form.words)
                attributes += (word for word in words if word not in OF_THE_SCHEMATIC)
            elif form.head in {"fp_text", "property"}:
                texts.append(self._without_value(form))
            elif form.head not in OF_THE_PLACEMENT:
                continue
            others.append(form)
        look = " ".join([*attributes, self._without(others, footprint, footprint.words[0].end)])
        return look, _SIMPLE_FORMS_OF_ONE_PART.sub("", "".join(texts))

    def _place(self, footprint: Node) -> tuple[int, int, str]:
        """Where the text says how a footprint lies on the board, and the same at 0, 0.

        KiCad 11 has a ``transform`` form for it. Up to KiCad 10 it is ``at``, which isn't in
        this tree, so it can only be between the forms that are. Without it, nothing is turned.
        """
        transform = footprint.first("transform")
        if transform is not None:
            kept = [form for form in transform.children if form.head != "translate"]
            turned = " ".join(self.board[form.start : form.end] for form in kept)
            return transform.start, transform.end, f"(transform {turned})"
        start = footprint.start
        for form in footprint.children:
            if (found := _PLACE.search(self.board, start, form.start)) is not None:
                break
            start = form.end
        else:
            found = _PLACE.search(self.board, start, footprint.end)
        if found is None:
            return start, start, ""
        return found.start(), found.end(), f"(at 0 0 {found['angle']})"

    def _without(self, forms: Iterable[Node], footprint: Node, start: int) -> str:
        """The text of a footprint from ``start`` on, without some of its forms and its place.

        Its angle stays, at the end.
        """
        first, last, turned = self._place(footprint)
        kept: list[str] = []
        for begin, end in sorted([(first, last), *((form.start, form.end) for form in forms)]):
            kept.append(self.board[start:begin])
            start = end
        kept.append(self.board[start : footprint.end - 1])
        return f"{_SIMPLE_FORMS_OF_ONE_PART.sub('', ''.join(kept))} {turned})"

    def _without_value(self, item: Node) -> str:
        """A text, or a field without what this part has in it. The user's own fields are out."""
        name, value = item.text() or "", item.word(1)
        if name.casefold() in LIBRARY_FIELDS and value is not None:
            return name + self.board[value.end : item.end]
        return self.board[item.start : item.end] if item.head == "fp_text" else ""

    def _only_pads(self, footprint: Node) -> str:
        """A placement without its drawing and its place, the same for all with the same pads."""
        others = (form for form in footprint.children if form.head != "pad")
        return self._without(others, footprint, footprint.start)

    def _twins(self, name: str, placements: Iterable[Node]) -> Iterator[_Twins]:
        """The placements in groups that look alike, whatever texts they have."""
        alike: dict[str, dict[str, list[Node]]] = {}
        for node in placements:
            look, texts = self._look(node)
            alike.setdefault(look, {}).setdefault(texts, []).append(node)
        for by_texts in alike.values():
            usual = max(by_texts.values(), key=len)
            node = min(usual, key=lambda item: number_order(placed_reference(item)))
            count = sum(map(len, by_texts.values()))
            yield _Twins(
                PlacedFootprint(self.board[node.start : node.end], name, self._facts),
                placed_reference(node),
                (count, count, len(usual)),
            )

    def _copies(self, footprints: Iterable[str]) -> list[Node]:
        """The placements of a footprint, given by its IDs."""
        placements = [node for item in sorted(footprints) for node in self._placed.get(item, [])]
        return linked_copies(placements)

    def lost_pads(self, footprints: Iterable[str], library: str) -> set[str]:
        """The pads of a footprint on the board that the library's version doesn't have.

        An update from the library would take them off their nets. ``footprints`` are its IDs,
        and ``library`` is the text of that version.
        """
        placed = {pad for copy in self._copies(footprints) for pad in pad_names(copy)}
        return placed.difference(pad_names(read_footprint(library)))

    def as_library_parts(self, placements: Iterable[Node]) -> tuple[str, ...]:
        """What a library would have for some placements, each version of the pads once.

        Only the pads are in it. A placement that kt can't turn back doesn't count.
        """
        parts: dict[str, None] = {}
        for text in dict.fromkeys(map(self._only_pads, placements)):
            with suppress(RecoveryError, PlacementError, SExprError):
                parts[PlacedFootprint(text, "", self._facts).library_part()] = None
        return tuple(parts)

    def drifts(self, footprints: Iterable[str], library: str) -> dict[Drift, list[str]]:
        """What the board has elsewhere than the library's version, and the parts that have it.

        ``footprints`` and ``library`` are as in ``lost_pads``. A copy whose pads kt can't turn
        back to where a library would have them doesn't count.
        """
        same = footprint_fingerprint(library)
        alike: dict[str, list[str]] = {}
        for copy in self._copies(footprints):
            alike.setdefault(self._only_pads(copy), []).append(placed_reference(copy))
        found: dict[Drift, list[str]] = {}
        for text, references in alike.items():
            if placed_fingerprint(text) != same:
                with suppress(RecoveryError, PlacementError, SExprError):
                    pads = PlacedFootprint(text, "", self._facts).library_part()
                    if drift := compare_versions(pads, library):
                        found.setdefault(drift, []).extend(references)
        return found

    def prefer_own(self, footprints: Collection[str], library: str) -> bool:
        """Whether an update from the library would move or drop a pad or a hole of the design.

        A design that lacks a pad may be out of date. So its version isn't preferred then, unless
        the library has lost another one.
        """
        if self.lost_pads(footprints, library):
            return True
        drifts = self.drifts(footprints, library)
        return bool(drifts) and not any(drift.lacks for drift in drifts)

    def own_version(self, name: str, footprints: Collection[str]) -> str | None:
        """What ``library_part`` has, if every placement has these pads and holes.

        Otherwise no single version is the design's. There is none either if kt can't take it
        from this board.
        """
        with suppress(RecoveryError):
            own = self.library_part(name, footprints)
            if own is not None and self.agree_with(footprints, own):
                return own
        return None

    def agree_with(self, footprints: Collection[str], library: str) -> bool:
        """Whether an update from the library would leave every pad and hole where it is."""
        return not self.lost_pads(footprints, library) and not self.drifts(footprints, library)

    def library_part(self, name: str, footprints: Collection[str]) -> str | None:
        """The file that a library would have for a footprint, or None if it isn't on the board.

        ``footprints`` are its IDs. Of the version that most placements have, one that lies on
        the front and isn't turned is the closest to the original.
        """
        try:
            part = self._usual_part(name, footprints)
            if part is not None:
                check_part(part)
        except SExprError as error:
            raise RecoveryError(
                f"the board's copy has a mistake: {error}. 'kt verify' says in which line it is"
            ) from error
        return part

    def _usual_part(self, name: str, footprints: Collection[str]) -> str | None:
        twins = self._twins(name, self._copies(footprints))
        copies: list[_BoardCopy] = []
        problems: list[PlacementError] = []
        for group in sorted(twins, key=lambda group: group.effort):
            try:
                copies.append(_BoardCopy(group.placed.library_part(), group.shares))
            except PlacementError as error:
                problems.append(error)
        if problems and not copies:
            raise RecoveryError(
                f"kt can't take it from the board, because {problems[0]}. {_EXPORT}"
            )
        return _most_common(copies).text if copies else None
