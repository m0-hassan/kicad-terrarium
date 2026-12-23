"""Take a part that no library here has from the project's own copies.

KiCad keeps a complete copy of every used symbol in its sheet, and of every footprint on the
board. It draws and makes the design from these copies. So they are what the design really
uses, even if KiCad has renamed the part since or its library is on another computer.

Copies of one part can differ, because somebody edited a placement, or the library changed in
between. Then the version counts that most placements have. All versions of a symbol have to
connect in the same way, though, so that no wire can miss its pin later.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from kicad_terrarium.core.discover import (
    FIRST_LITERAL_TILDE,
    cached_symbols,
    file_version,
    lib_id_word,
    placed_symbols,
    read_schematic,
)
from kicad_terrarium.core.extract import SymbolDefinition
from kicad_terrarium.core.fingerprints import connections
from kicad_terrarium.core.footprints import (
    board_footprints,
    linked_copies,
    placed_reference,
    read_board,
)
from kicad_terrarium.core.formats import BOARD_VERSIONS, library_version_for
from kicad_terrarium.core.matching import number_order, shortened
from kicad_terrarium.core.placement import (
    LIBRARY_FIELDS,
    OF_THE_PLACEMENT,
    BoardFacts,
    PlacedFootprint,
    PlacementError,
    board_facts,
)
from kicad_terrarium.core.sexpr import Node, apply_replacements, parse, simple_forms

_FORMAT_OF_KICAD_6 = 20211014
_ONE_LEVEL = re.compile(r"^(?:\t|  )", re.MULTILINE)
_NUMBER = re.compile(r"-?(?:\d+\.?\d*|\.\d+)")
_IDENTIFIERS = frozenset({"id", "members", "tstamp", "uuid"})
_OF_ONE_PART = re.compile(simple_forms("net", "pinfunction", "pintype", "tstamp", "uuid"))
_PLACE = re.compile(simple_forms("at"))
_EXPORT = (
    "In KiCad, save the footprints of the board with File > Export > Footprints... to a new "
    "library that has the missing name, and seal again"
)


class RecoveryError(ValueError):
    """The project has copies of a part, but kt can't make one library part of them."""


@dataclass
class _SheetCopy:
    """One copy of a symbol in a sheet, and the references of the parts that use it.

    ``name`` is the library's name for the symbol, as the sheet writes it.
    """

    sheet: Path
    symbol: Node
    name: str
    parts: list[str] = field(default_factory=list)


class SymbolCopies:
    """The copies of library symbols that a project's sheets keep."""

    def __init__(self, sheets: Mapping[Path, str]) -> None:
        self.sheets = sheets

    @cached_property
    def _used(self) -> dict[str, list[_SheetCopy]]:
        """The copies that parts really use, by the library symbol they were made from."""
        found: dict[str, dict[tuple[Path, str], _SheetCopy]] = {}
        for sheet, text in self.sheets.items():
            copies = dict(cached_symbols(text))
            placements = read_schematic(text).all("symbol")
            for placement, part in zip(placements, placed_symbols(text), strict=True):
                symbol = copies.get(part.definition)
                if symbol is not None:
                    name = lib_id_word(placement).text.partition(":")[2]
                    found.setdefault(str(part.symbol_id), {}).setdefault(
                        (sheet, part.definition), _SheetCopy(sheet, symbol, name)
                    ).parts.append(part.reference)
        return {symbol: list(copies.values()) for symbol, copies in found.items()}

    def library_part(self, symbols: Collection[str]) -> SymbolDefinition | None:
        """The symbol the way a library would have it, or None if no sheet has a copy.

        ``symbols`` are its IDs. It has several if the project took it from several libraries.
        """
        versions: dict[str, tuple[SymbolDefinition, list[str]]] = {}
        for copy in (copy for symbol in sorted(symbols) for copy in self._used.get(symbol, [])):
            made = self._definition(copy)
            block = made.block.replace("\r\n", "\n")
            known, parts = versions.get(block, (made, []))
            newest = max(known, made, key=lambda item: int(item.version))
            versions[block] = newest, [*parts, *copy.parts]
        if not versions:
            return None
        users: dict[str, list[str]] = {}
        for block, (_definition, parts) in versions.items():
            users.setdefault(connections(block), []).extend(parts)
        if len(users) > 1:
            groups = sorted(users.values(), key=len, reverse=True)
            named = (sorted(set(parts), key=number_order) for parts in groups)
            raise RecoveryError(
                "the sheets have versions of it with different pins, "
                f"{', '.join(f'one for {shortened(parts)}' for parts in named)}. In KiCad, choose "
                "Edit with Symbol Editor on a part that has the right one, save that to a library "
                "with File > Save Copy As..., give it to all of them with Edit > Change "
                "Symbols..., and seal again"
            )
        return max(versions.values(), key=lambda item: (len(item[1]), int(item[0].version)))[0]

    def _definition(self, copy: _SheetCopy) -> SymbolDefinition:
        """A copy without the library in its name, and without the number of an edited one.

        The name of every unit starts with that of its symbol. Older formats write "~" for an
        empty value, which would become a real one beside symbols from a newer library.
        """
        text = self.sheets[copy.sheet]
        version = file_version(read_schematic(text))
        block = text[copy.symbol.start : copy.symbol.end]
        root = parse(block, "symbol")
        title = root.words[0]
        before = title.text.partition(":")[2] or title.text
        edits = [title.replaced_by(copy.name)]
        for unit in root.all("symbol") if before != copy.name else ():
            word = unit.words[0]
            if word.text.startswith(f"{before}_"):
                edits.append(word.replaced_by(copy.name + word.text[len(before) :]))
        if 0 < version < FIRST_LITERAL_TILDE:
            for form in root.walk():
                if form.head in {"name", "number", "property"}:
                    edits += [word.replaced_by("") for word in form.words if word.text == "~"]
        block = _ONE_LEVEL.sub("", apply_replacements(block, edits))
        return SymbolDefinition(block, str(library_version_for(version)), copy.sheet)


def _plain(form: Node, *, upright: bool = False) -> str:
    """A form without identifiers and rounding errors, to compare copies of one footprint.

    KiCad turns a text around to keep it readable, which ``upright`` ignores.
    """
    words = [
        repr(round(float(word.text), 4) + 0.0) if _NUMBER.fullmatch(word.text) else word.text
        for word in form.words
    ]
    if form.head == "layers":
        words.sort()
    if upright and form.head == "at" and len(words) > 2 and _NUMBER.fullmatch(words[2]):
        words[2] = repr(float(words[2]) % 180)
    kept = (child for child in form.children if child.head not in _IDENTIFIERS)
    return f"({' '.join([form.head, *words, *(_plain(item, upright=upright) for item in kept)])})"


class _BoardCopy:
    """A library part made from one placement, which stands for all that look like it.

    ``shares`` says how many placements have its pads, its drawing, and its texts.
    """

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
        if facts.version > BOARD_VERSIONS[10]:
            raise RecoveryError(f"kt can't take it from a board of KiCad 11 yet. {_EXPORT}")
        return facts

    def _look(self, footprint: Node) -> tuple[str, str]:
        """What a placement looks like, and its texts without what the fields say.

        Both are only the same if nothing but the position, the nets and the part differs.
        Most parts on a board have many such twins, and only one of them has to be converted.
        The footprint's own angle has to be the same too, because those of its pads include it.
        Its place is the first one in the text, and isn't in this tree.
        """
        drawn: list[str] = []
        texts: list[str] = []
        start = footprint.words[0].end
        for form in footprint.children:
            if form.head in {"fp_text", "property"}:
                name, value = form.text() or "", form.word(1)
                if name.casefold() in LIBRARY_FIELDS and value is not None:
                    texts.append(f"{name}{self.board[value.end : form.end]}")
                elif form.head == "fp_text":
                    texts.append(self.board[form.start : form.end])
            elif form.head == "attr":
                drawn.append(" ".join(word.text for word in form.words if word.text != "dnp"))
            elif form.head not in OF_THE_PLACEMENT:
                continue
            drawn.append(self.board[start : form.start])
            start = form.end
        drawn.append(self.board[start : footprint.end])
        look = _OF_ONE_PART.sub("", "".join(drawn))
        place = _PLACE.search(look)
        if place is not None:
            turned = " ".join(place[0].split()[3:])
            look = f"{turned}{look[: place.start()]}{look[place.end() :]}"
        return look, _OF_ONE_PART.sub("", "".join(texts))

    def library_part(self, name: str, footprints: Collection[str]) -> str | None:
        """The file that a library would have for a footprint, or None if it isn't on the board.

        ``footprints`` are its IDs. Of the version that most placements have, one that lies on
        the front and isn't turned is the closest to the original.
        """
        placements = [node for item in sorted(footprints) for node in self._placed.get(item, [])]
        alike: dict[str, dict[str, list[Node]]] = {}
        for node in linked_copies(placements):
            look, texts = self._look(node)
            alike.setdefault(look, {}).setdefault(texts, []).append(node)
        found: list[tuple[tuple[bool, bool, bool, object], PlacedFootprint, tuple[int, int, int]]]
        found = []
        for group in alike.values():
            usual = max(group.values(), key=len)
            node = min(usual, key=lambda item: number_order(placed_reference(item)))
            placed = PlacedFootprint(self.board[node.start : node.end], name, self._facts)
            turned = placed.turned % 360
            order = number_order(placed_reference(node))
            effort = placed.flipped, turned != 0, turned % 90 != 0, order
            count = sum(map(len, group.values()))
            found.append((effort, placed, (count, count, len(usual))))
        copies: list[_BoardCopy] = []
        problems: list[PlacementError] = []
        for _effort, placed, shares in sorted(found, key=lambda item: item[0]):
            try:
                copies.append(_BoardCopy(placed.library_part(), shares))
            except PlacementError as error:
                problems.append(error)
        if problems and not copies:
            raise RecoveryError(
                f"kt can't take it from the board, because {problems[0]}. {_EXPORT}"
            )
        return _most_common(copies).text if copies else None
