"""Which parts are worth a look into the datasheet before an audit, and where to note it.

``audit`` compares a part with a file that says what its datasheet says. Such a file pays for
parts that somebody drew or downloaded, and for KiCad's general symbols, which exist for every
order of pins. KiCad's own chips were compared with their datasheets when KiCad got them.

A file that was made from the symbol always agrees with it. So the list says which part it is
and where its datasheet is, but not what its symbol has for pins.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from kicad_terrarium.core.datasheets import FOLDER, file_name, read_datasheets, written_name
from kicad_terrarium.core.definitions import read_definitions
from kicad_terrarium.core.formats import kicad_for_sheets
from kicad_terrarium.core.installed import kicads_own
from kicad_terrarium.core.io import read_utf8
from kicad_terrarium.core.kicad import find_setup
from kicad_terrarium.core.kinds import FOOTPRINTS, SYMBOLS, LibraryKind
from kicad_terrarium.core.managed import TERRARIUM_LIBRARY_PREFIX
from kicad_terrarium.core.matching import number_order
from kicad_terrarium.core.models import Diagnostic, PlacedSymbol, SymbolId
from kicad_terrarium.core.parts import soldered_units, whole_parts
from kicad_terrarium.core.portable import existing_spelling
from kicad_terrarium.core.project import read_sheet_tree, root_to_check
from kicad_terrarium.core.resolve import resolve_library_details
from kicad_terrarium.core.stock import stock_libraries

FEWEST_PINS = 3
_BLANK = {"", "~"}
_EVERY_ORDER_OF_PINS = re.compile(r"[QD]_")
_NAMES_THE_PART = re.compile(
    r"mpn|part.?(no|num|#)|manufacturer|mfr|mfg|lcsc|jlc|digi.?key|mouser|order", re.IGNORECASE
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
        nickname, _colon, name = part.partition(":")
        library: str | None = nickname.removeprefix(TERRARIUM_LIBRARY_PREFIX)
        if library == nickname:
            row = self.rows[kind.table_name].get(nickname)
            library = kicads_own(self.setup, kind, nickname, row)
        if library is None or self.stock is None:
            return False
        return self.stock.releases_with(kind.stock, library, name) is not None


class _Files:
    """The datasheet files of a project, and the names of those that it doesn't have yet."""

    def __init__(self, folder: Path, parts: Sequence[tuple[str, SymbolId]]) -> None:
        self.folder = folder
        named = {file_name(name) for value, symbol in parts for name in (value, symbol.name)}
        known, self.problems = read_datasheets(folder, named)
        self.there = {name: sheet.path for name, sheet in known.items() if sheet is not None}
        self.there |= {item.path.stem.casefold(): item.path for item in self.problems if item.path}
        self.values = Counter(file_name(value) for value, _symbol in parts)

    def find(self, value: str, symbol: SymbolId) -> tuple[Path, bool]:
        """The file of a part and whether it exists.

        A new one gets the part's value as its name, unless different parts have that value.
        """
        for name in (file_name(value), file_name(symbol.name)):
            if name in self.there:
                return self.there[name], True
        is_clear = value not in _BLANK and self.values[file_name(value)] == 1
        new = f"{written_name(value if is_clear else symbol.name)}.json"
        return existing_spelling(self.folder, self.folder / FOLDER / new), False


def _reasons(own: _KicadsOwn, symbol: SymbolId, value: str, footprints: Iterable[str]) -> list[str]:
    """What about a part nobody has compared with its datasheet yet, in stable words."""
    found = []
    if not own.has(SYMBOLS, str(symbol)):
        found.append("own-symbol")
    elif _EVERY_ORDER_OF_PINS.match(symbol.name) and value != symbol.name:
        found.append("general-symbol")
    if not all(own.has(FOOTPRINTS, footprint) for footprint in footprints):
        found.append("own-footprint")
    return found


def _numbers(items: Iterable[PlacedSymbol]) -> dict[str, str]:
    """The fields with a maker or an order number, by their name."""
    found: dict[str, str] = {}
    for item in items:
        for name, written in item.fields.items():
            if _NAMES_THE_PART.search(name) and written.strip() not in _BLANK:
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
        for unit in soldered_units(sheet, text, read_definitions(text))
    )
    parts: dict[tuple[str, SymbolId], list[PlacedSymbol]] = {}
    for part in whole_parts(units):
        if part.definition is not None and len(part.definition.pins) >= FEWEST_PINS:
            same = part.item.value.strip(), part.item.symbol_id
            parts.setdefault(same, []).append(part.item)

    own, files = _KicadsOwn(root, texts.values()), _Files(root.parent, list(parts))
    found: list[Candidate] = []
    for (value, symbol), items in parts.items():
        footprints = sorted({item.footprint for item in items if item.footprint})
        reasons = _reasons(own, symbol, value, footprints)
        if reasons:
            links = (item.fields.get("datasheet", "").strip() for item in items)
            file, exists = files.find(value, symbol)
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
