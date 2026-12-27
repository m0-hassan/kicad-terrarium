"""Read what a schematic places, and edit those exact spans.

KiCad matches its own field names in any letter case, and lets a placement take
its footprint from several places: the ``Footprint`` field, an instance on one
sheet path, or a design variant. Everything here follows the order and rules of
KiCad's reader, ``sch_io_kicad_sexpr_parser.cpp``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import replace
from itertools import starmap
from pathlib import Path
from types import MappingProxyType

from kicad_terrarium.core.models import FootprintId, PlacedSymbol, SymbolId
from kicad_terrarium.core.sexpr import (
    Node,
    Replacement,
    SExprError,
    Word,
    apply_replacements,
    outline,
    parse,
    quote,
)

Places = Mapping[Path, Collection[str]]

FIRST_LITERAL_TILDE = 20250318
_SHEET_FILE_FIELDS = {"sheetfile", "sheet file"}
_WHOLE_NUMBER = re.compile(r"\d+")


def file_version(root: Node) -> int:
    """The ``(version N)`` of a KiCad document, or 0 when it has none.

    KiCad reads the digits at its start, so ``2.02412e+07`` is version 2.
    """
    value = root.value_of("version")
    if value is None:
        return 0
    digits = _WHOLE_NUMBER.match(value)
    if digits is None:
        raise SExprError(f"invalid format version: {value!r}")
    return int(digits[0])


def read_schematic(text: str) -> Node:
    return parse(text, "kicad_sch")


def symbol_name(written: str) -> str:
    """A symbol name or ID as KiCad compares it; older files escape the slash."""
    return written.replace("{slash}", "/")


def own_name(symbol: Node) -> str:
    """The name of a symbol in a library.

    Libraries rescued by KiCad 5 write ``library:NAME``, and KiCad drops that prefix.
    """
    written = symbol_name(symbol.words[0].text)
    return written.partition(":")[2] or written


def is_hidden(item: Node) -> bool:
    """Whether a symbol doesn't show a pin, or the names or numbers of all its pins.

    KiCad writes ``(hide yes)``; before version 9 it was the bare word ``hide``. In a symbol,
    KiCad 10 can load nothing else but ``(hide no)``.
    """
    form = item.first("hide")
    if form is not None:
        return form.text() != "no"
    return any(word.text == "hide" and not word.quoted for word in item.words)


def _field(node: Node) -> tuple[str, Word]:
    """A ``(property ...)`` form's name in lower case, and its value."""
    words = node.words
    if words and words[0].text == "private" and not words[0].quoted:
        words = words[1:]
    if len(words) < 2:
        raise SExprError("a field has no name or no value")
    return words[0].text.casefold(), words[1]


def _fields(placement: Node) -> dict[str, str]:
    """A placement's fields by their name in lower case."""
    return {name: word.text for name, word in map(_field, placement.all("property"))}


def lib_id_word(placement: Node) -> Word:
    """The library link of a placed symbol, which every placement has to have."""
    link = placement.first("lib_id")
    word = link.word() if link is not None else None
    if word is None:
        raise SExprError("a placed symbol has no library link")
    return word


def find_lib_ids(text: str) -> list[str]:
    """Return every placed symbol's ``lib_id`` in source order.

    Groups made from a design block have a ``lib_id`` too, but it names the block
    rather than a symbol.
    """
    placements = read_schematic(text).all("symbol")
    return [symbol_name(lib_id_word(placement).text) for placement in placements]


def sheet_files(text: str) -> list[str]:
    """The file name written in every child sheet. KiCad 6 called it "Sheet file"."""
    names: list[str] = []
    for sheet in read_schematic(text).all("sheet"):
        fields = map(_field, sheet.all("property"))
        written = [word.text for name, word in fields if name in _SHEET_FILE_FIELDS]
        if not written or not written[-1]:
            raise SExprError("a child sheet has no file name")
        names.append(written[-1])
    return names


def child_sheet_ids(text: str) -> list[str]:
    """The identifier of every child sheet, in the same order as ``sheet_files``."""
    return [
        parse(text[sheet.start : sheet.end], everything=True).value_of("uuid") or ""
        for sheet in read_schematic(text).all("sheet")
    ]


def unsoldered_child_sheets(text: str) -> set[str]:
    """The identifiers of the child sheets that are set to be left off the board or unpopulated."""
    sheets = zip(child_sheet_ids(text), read_schematic(text).all("sheet"), strict=True)
    return {
        identifier
        for identifier, sheet in sheets
        if _switched_on(sheet, "dnp", False) or not _switched_on(sheet, "on_board", True)
    } - {""}


def document_id(text: str) -> str:
    """The identifier of a schematic file."""
    return outline(text, "kicad_sch", frozenset({"uuid"})).value_of("uuid") or ""


def parts_by_field(
    sheets: Mapping[Path, str], field: str, places: Places = MappingProxyType({})
) -> dict[str, list[str]]:
    """What the parts have in one field, and the references of those that have it.

    ``places`` are the paths by which a project reaches each sheet, as KiCad writes them beside a
    reference. Symbols for power and ground are no parts.
    """
    found: dict[str, set[str]] = {}
    for sheet, text in sheets.items():
        for placement in read_schematic(text).all("symbol"):
            fields = _fields(placement)
            if (value := fields.get(field)) and not _is_virtual(placement):
                names = _names(placement, places.get(sheet, ()))
                found.setdefault(value, set()).update(reference for reference, _unit in names)
    return {value: sorted(parts) for value, parts in sorted(found.items())}


def parts_by_symbol(sheets: Mapping[Path, str], places: Places) -> dict[str, list[str]]:
    """The references of the parts by the ID of their symbol, for power and ground too."""
    found: dict[str, set[str]] = {}
    for sheet, text in sheets.items():
        for part in placed_symbols(text, places.get(sheet, ())):
            found.setdefault(str(part.symbol_id), set()).add(part.reference)
    return {symbol: sorted(parts) for symbol, parts in found.items()}


def cached_symbols(text: str) -> list[tuple[str, Node]]:
    """The copies of library symbols that a schematic keeps, with the name of each."""
    return [
        (symbol_name(symbol.text() or ""), symbol)
        for cache in read_schematic(text).all("lib_symbols")
        for symbol in cache.all("symbol")
    ]


def _instance_paths(placement: Node) -> Iterator[Node]:
    for instances in placement.all("instances"):
        for project in instances.all("project"):
            yield from project.all("path")


def _names(placement: Node, places: Collection[str]) -> list[tuple[str, int]]:
    """What this project calls a part, and the unit it is, for each place that has its sheet.

    A sheet can belong to several projects, or lie in one of them several times. Each place has a
    reference and a unit of its own. The part itself has those that KiCad showed last, which come
    first here.
    """
    shown = _fields(placement).get("reference", "?")
    unit = placed_number(placement, "unit")
    here = [
        (path.value_of("reference") or "?", placed_number(path, "unit", default=unit))
        for path in _instance_paths(placement)
        if path.text() in places
    ]
    return sorted(dict.fromkeys(here), key=lambda name: name[0] != shown) or [(shown, unit)]


def doubled_references(sheets: Mapping[Path, str], places: Places) -> dict[str, int]:
    """The references that several parts have, each with the number of these parts.

    The units of one part share a reference too, but each of them has a number of its own.
    """
    uses: Counter[tuple[str, str]] = Counter()
    for sheet, text in sheets.items():
        for placement in read_schematic(text).all("symbol"):
            unit = placement.value_of("unit") or "1"
            here = [
                (path.value_of("reference") or "?", path.value_of("unit") or unit)
                for path in _instance_paths(placement)
                if path.text() in places.get(sheet, ())
            ]
            uses.update(here or [(_fields(placement).get("reference", "?"), unit)])
    found: dict[str, int] = {}
    for (reference, _unit), count in uses.items():
        if count > 1 and not reference.startswith("#"):
            found[reference] = max(count, found.get(reference, 0))
    return found


def _own_footprints(placement: Node) -> Iterator[Word]:
    """Every footprint a placement is given outside its variants, in source order."""
    for child in placement.children:
        if child.head == "property":
            name, value = _field(child)
            if name == "footprint":
                yield value
        elif child.head in {"default_instance", "instances"}:
            for node in child.walk():
                if node.head == "footprint" and node.words:
                    yield node.words[0]


def variant_footprints(owner: Node) -> Iterator[Word]:
    """Footprints that design variants give to a placement or a board footprint."""
    for variant in owner.all("variant"):
        for field in variant.all("field"):
            value = field.first("value")
            if (field.value_of("name") or "").casefold() == "footprint" and value is not None:
                yield from value.words[:1]


def _means_blank(root: Node) -> set[str]:
    """Values that leave a field empty; "~" stopped being one in KiCad 10's format."""
    return {"", "~"} if file_version(root) < FIRST_LITERAL_TILDE else {""}


def _is_footprint(written: str) -> bool:
    try:
        FootprintId.parse(written)
    except ValueError:
        return False
    return True


def footprint_words(text: str) -> list[Word]:
    """Every place in a schematic that names a footprint.

    A part that isn't on the board can have any note in that field, such as "N/A". The
    symbols for power and ground, whose references start with ``#``, never are.
    """
    root = read_schematic(text)
    words: list[Word] = []
    for placement in root.all("symbol"):
        named = list(_own_footprints(placement))
        for path in _instance_paths(placement):
            named += variant_footprints(path)
        on_board = _switched_on(placement, "on_board", True) and not _is_virtual(placement)
        words += (word for word in named if on_board or _is_footprint(word.text))
    for instances in root.all("symbol_instances"):
        for path in instances.all("path"):
            reference = path.first("reference")
            on_board = reference is None or not (reference.text() or "").startswith("#")
            named = [node.words[0] for node in path.all("footprint") if node.words]
            words += (word for word in named if on_board or _is_footprint(word.text))
    blank = _means_blank(root)
    return [word for word in words if word.text not in blank]


def _is_virtual(placement: Node) -> bool:
    return _fields(placement).get("reference", "").startswith("#")


def _switched_on(placement: Node, head: str, default: bool) -> bool:
    field = placement.first(head)
    if field is None:
        return default
    return field.text() in {None, "yes", "true"}


def placed_number(placement: Node, *heads: str, default: int = 1) -> int:
    """The unit or the body style of a placement. KiCad may leave out the first one."""
    written = next(filter(None, map(placement.value_of, heads)), "")
    return int(written) if written.isdecimal() else default


def _placed_symbol(placement: Node, blank: set[str]) -> PlacedSymbol:
    try:
        written = symbol_name(lib_id_word(placement).text)
        symbol_id = SymbolId.parse(written) if ":" in written else SymbolId("", written)
    except SExprError:
        raise
    except ValueError as error:
        raise ValueError(f"placed symbol has {error}") from error
    fields = _fields(placement)
    footprints = [word.text for word in _own_footprints(placement)]
    footprint = footprints[-1] if footprints else ""
    return PlacedSymbol(
        reference=fields.get("reference", "?"),
        symbol_id=symbol_id,
        value=fields.get("value", ""),
        footprint="" if footprint in blank else footprint,
        on_board=_switched_on(placement, "on_board", True),
        dnp=_switched_on(placement, "dnp", False),
        definition=symbol_name(placement.value_of("lib_name") or str(symbol_id)),
        unit=placed_number(placement, "unit"),
        remapped=any(node.head == "pin_map_override" for node in placement.walk()),
        fields=fields,
    )


def placed_in(sheet: Node, places: Collection[str] = ()) -> Iterator[tuple[Node, PlacedSymbol]]:
    """Every part that a sheet places, with its form in the file.

    ``places`` are those where the project has this sheet. If there are several, each part comes
    once for every one of them. Without them it has the name in its field.
    """
    blank = _means_blank(sheet)
    for placement in sheet.all("symbol"):
        part = _placed_symbol(placement, blank)
        for reference, unit in _names(placement, places):
            yield placement, replace(part, reference=reference, unit=unit)


def placed_symbols(text: str, places: Collection[str] = ()) -> list[PlacedSymbol]:
    """The parts that a sheet places, as ``placed_in`` names them."""
    return [part for _placement, part in placed_in(read_schematic(text), places)]


def kept_by_kicad_6(text: str) -> dict[str, dict[str, str]]:
    """The reference, unit, value and footprint of every part of a project, by the path to it.

    KiCad 6 kept them in the root sheet. They count more than the fields of the parts.
    """
    return {
        path.text() or "": {
            head: path.value_of(head) or "" for head in ("reference", "unit", "value", "footprint")
        }
        for instances in read_schematic(text).all("symbol_instances")
        for path in instances.all("path")
    }


def _as_instance(place: str, part: Mapping[str, str]) -> str:
    """One use of a part, as KiCad 7 and newer write it beside the part."""
    reference, unit = quote(part["reference"]), quote(part["unit"])
    return f"(path {quote(place)} (reference {reference}) (unit {unit}))"


def with_kept_fields(
    text: str, places: Collection[str], kept: Mapping[str, Mapping[str, str]]
) -> str:
    """A sheet of KiCad 6 with what its parts have in the root sheet, written as KiCad 7 does it.

    Each of the ``places`` where the project has this sheet has a reference of its own. The value
    and the footprint are those of the one that KiCad showed last.
    """
    replacements: list[Replacement] = []
    for placement in parse(text, "kicad_sch", everything=True).all("symbol"):
        fields = dict(map(_field, placement.all("property")))
        paths = {
            place: "/".join(["", *place.split("/")[2:], placement.value_of("uuid") or ""])
            for place in places
        }
        known = {place: kept[path] for place, path in paths.items() if path in kept}
        if not known or placement.first("instances") is not None or "reference" not in fields:
            continue
        shown = fields["reference"].text
        entries = [*known.values()]
        here = next((entry for entry in entries if entry["reference"] == shown), entries[0])
        for name, value in here.items():
            if value and name in fields and fields[name].text != value:
                replacements.append(fields[name].replaced_by(value))
        uses = " ".join(starmap(_as_instance, known.items()))
        end = placement.end - 1
        replacements.append((end, end, f' (instances (project "" {uses}))'))
    return apply_replacements(text, replacements)


Decider = Callable[[PlacedSymbol], str | None]


def reassign_footprints(
    text: str, decide: Decider, places: Collection[str] = ()
) -> tuple[str, list[tuple[str, str]]]:
    """Rewrite the Footprint field of each part that ``decide`` picks one for.

    The copies of a part on a sheet that is used several times share that field.
    """
    replacements: dict[int, Replacement] = {}
    applied: list[tuple[str, str]] = []
    for placement, part in placed_in(read_schematic(text), places):
        fields = dict(map(_field, placement.all("property")))
        if "footprint" not in fields:
            continue
        chosen = decide(part)
        if chosen is None or chosen == part.footprint:
            continue
        replacements[placement.start] = fields["footprint"].replaced_by(chosen)
        applied.append((part.reference, chosen))
    return apply_replacements(text, [*replacements.values()]), applied
