"""Which parts are worth a look into the datasheet before an audit, and where to note it.

``audit`` compares a part with a file that says what its datasheet says. Such a file pays for
parts that somebody drew or downloaded, and for KiCad's general symbols, which exist for every
order of pins. KiCad's own chips were compared with their datasheets when KiCad got them.

A file that was made from the symbol always agrees with it. So the list says which part it is
and where its datasheet is, but not what its symbol has for pins.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from kicad_terrarium.core.datasheets import (
    FOLDER,
    NOT_THE_PART,
    PartNames,
    is_general,
    read_datasheets,
)
from kicad_terrarium.core.definitions import read_definitions
from kicad_terrarium.core.discover import placed_symbols
from kicad_terrarium.core.fingerprints import copied_symbol
from kicad_terrarium.core.formats import kicad_for_sheets
from kicad_terrarium.core.installed import kicads_own
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.kicad import find_setup
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS, LibraryKind
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_PREFIX
from kicad_terrarium.core.matching import number_order
from kicad_terrarium.core.models import Diagnostic, PlacedSymbol, SymbolId
from kicad_terrarium.core.parts import Part, soldered_units, whole_parts
from kicad_terrarium.core.portable import existing_spelling
from kicad_terrarium.core.project import read_sheet_tree, root_to_check
from kicad_terrarium.core.resolve import resolve_library_details
from kicad_terrarium.core.stock import stock_libraries, symbol_fingerprints

FEWEST_PINS = 3
_BLANK = {"", "~"}
_NAMES_THE_PART = re.compile(
    r"mpn|part.?(no|num|#)|manufacturer|mfr|mfg|lcsc|jlc|digi.?key|mouser|order|^m[fp]$|^p/?n$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Candidate:
    """One part to look up.

    ``numbers`` are the fields that name the exact part to order. ``reasons`` says what about it
    isn't KiCad's own. ``file`` is where its datasheet file is, or where a new one goes.
    """

    value: str
    symbol: SymbolId
    references: tuple[str, ...]
    footprints: tuple[str, ...]
    link: str
    numbers: Mapping[str, str]
    reasons: tuple[str, ...]
    file: Path
    exists: bool


@dataclass(frozen=True)
class Worklist:
    """``left_out`` counts the kinds of parts with several pins that are KiCad's own."""

    candidates: list[Candidate]
    left_out: int
    problems: list[Diagnostic]


class _KicadsOwn:
    """Whether KiCad itself ships a part, also when it is a copy that ``seal`` made."""

    def __init__(self, root: Path, texts: Iterable[str]) -> None:
        self.setup = find_setup(root)
        self.stock = stock_libraries(kicad_for_sheets(texts))
        self.rows = {
            kind.table_name: resolve_library_details(self.setup, table_name=kind.table_name).rows
            for kind in (SYMBOLS, FOOTPRINTS)
        }

    def has(self, kind: LibraryKind, part: str) -> bool:
        library, name = self._original(kind, part), part.partition(":")[2]
        if library is None or self.stock is None:
            return False
        return self.stock.releases_with(kind.stock, library, name) is not None

    def has_changed(self, part: Part, texts: Mapping[Path, str]) -> bool:
        """Whether a design's copy of a symbol has pins that KiCad's own never had.

        Somebody edited it, or it is from KiCad 7 or older. Each unit can have a copy of its own.
        """
        symbol = str(part.item.symbol_id)
        library = self._original(SYMBOLS, symbol)
        if library is None:
            return False
        known = symbol_fingerprints(library, part.item.symbol_id.name)
        copies = {copied_symbol(texts[sheet], name) for sheet, name in part.copies}
        return not copies - {None} <= known

    def _original(self, kind: LibraryKind, part: str) -> str | None:
        """The library of KiCad's own that a part would be in."""
        nickname = part.partition(":")[0]
        library: str | None = nickname.removeprefix(TERRARIUM_LIBRARY_PREFIX)
        if library == nickname:
            row = self.rows[kind.table_name].get(nickname)
            library = kicads_own(self.setup, kind, nickname, row)
        return library


class _Files:
    """The datasheet files of a project, and the names of those that it doesn't have yet."""

    def __init__(self, folder: Path, names: PartNames) -> None:
        self.folder = folder
        self.names = names
        known, self.problems = read_datasheets(folder, names)
        self.there = {name: sheet.path for name, sheet in known.items() if sheet is not None}
        self.there |= {item.path.stem.casefold(): item.path for item in self.problems if item.path}

    def find(self, item: PlacedSymbol) -> tuple[Path, bool]:
        """The file of a part and whether it exists."""
        for name in self.names.of(item):
            if name in self.there:
                return self.there[name], True
        new = self.folder / FOLDER / f"{self.names.new(item)}.json"
        return existing_spelling(self.folder, new), False


def _reasons(
    own: _KicadsOwn, parts: Iterable[Part], texts: Mapping[Path, str], footprints: Iterable[str]
) -> list[str]:
    """What about a part nobody has compared with its datasheet yet, in stable words."""
    parts, found = list(parts), []
    item = parts[0].item
    if not own.has(SYMBOLS, str(item.symbol_id)):
        found.append("own-symbol")
    elif any(own.has_changed(part, texts) for part in parts):
        found.append("changed-symbol")
    elif is_general(item.symbol_id.name) and (
        item.value.strip() not in {*_BLANK, item.symbol_id.name}
        or _numbers(part.item for part in parts)
    ):
        found.append("general-symbol")
    if not all(own.has(FOOTPRINTS, footprint) for footprint in footprints):
        found.append("own-footprint")
    return found


def _numbers(items: Iterable[PlacedSymbol]) -> dict[str, str]:
    """The fields with a maker or an order number, by their name."""
    found: dict[str, str] = {}
    for item in items:
        for name, written in item.fields.items():
            known = written.strip() in _BLANK or NOT_THE_PART.search(name) is not None
            if _NAMES_THE_PART.search(name) and not known:
                found.setdefault(name, written.strip())
    return found


def datasheet_worklist(root: Path) -> Worklist:
    """The parts of a project that are worth a datasheet file, those of its own first."""
    root, notes = root_to_check(root)
    tree = read_sheet_tree(root)
    texts = {sheet: read_utf8(sheet) for sheet in tree.sheets}
    units = (
        unit
        for sheet, text in texts.items()
        for unit in soldered_units(sheet, text, read_definitions(text), tree.places.get(sheet, ()))
    )
    placed = [
        part
        for part in whole_parts(units)
        if part.definition is not None and len(part.definition.pins) >= FEWEST_PINS
    ]
    names = PartNames(item for text in texts.values() for item in placed_symbols(text))
    parts: dict[tuple[str, SymbolId, object], list[Part]] = {}
    for part in placed:
        same = part.item.value.strip(), part.item.symbol_id, names.part(part.item)
        parts.setdefault(same, []).append(part)

    own, files = _KicadsOwn(root, texts.values()), _Files(root.parent, names)
    found: list[Candidate] = []
    for (value, symbol, _part), same_parts in parts.items():
        items = [part.item for part in same_parts]
        footprints = sorted({item.footprint for item in items if item.footprint})
        reasons = _reasons(own, same_parts, texts, footprints)
        if reasons:
            links = (item.fields.get("datasheet", "").strip() for item in items)
            file, exists = files.find(items[0])
            found.append(
                Candidate(
                    value,
                    symbol,
                    tuple(sorted({item.reference for item in items}, key=number_order)),
                    tuple(footprints),
                    next((link for link in links if link not in _BLANK), ""),
                    _numbers(items),
                    tuple(reasons),
                    file,
                    exists,
                )
            )
    found.sort(key=lambda one: ("own-symbol" not in one.reasons, number_order(one.references[0])))
    return Worklist(found, len(parts) - len(found), [*notes, *tree.problems, *files.problems])
