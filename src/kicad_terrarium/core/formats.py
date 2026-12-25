"""What KiCad 10 and 11 can read, and what a format version changes.

Two questions live here. Can KiCad load this library at all? It drops a whole
symbol library or footprint folder when one part of it is unreadable. And does a
symbol keep its meaning under another version? KiCad reads some content according
to the file's ``(version N)``: a pin called "~" has no name before 20250318, and
really is called "~" after it.

The rules come from KiCad's own readers, ``sch_io_kicad_sexpr_parser.cpp`` and
``pcb_io_kicad_sexpr_parser.cpp`` in 10.0.3 and 11.0.0-rc1.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass

from kicad_terrarium.core.discover import (
    file_version,
    own_name,
    read_schematic,
    symbol_name,
)
from kicad_terrarium.core.footprints import read_board, read_footprint
from kicad_terrarium.core.grammar import first_mistake
from kicad_terrarium.core.measures import NUMBER
from kicad_terrarium.core.sexpr import Node, SExprError, outline, parse

SYMBOL_LIBRARY_VERSIONS = {10: 20251024, 11: 20261130}
SCHEMATIC_VERSIONS = {10: 20260306, 11: 20261130}
BOARD_VERSIONS = {10: 20260206, 11: 20261031}
NEWEST_KNOWN_VERSION = SYMBOL_LIBRARY_VERSIONS[11]
_FIRST_EXTRUDED_BODY = 20260410
_LIBRARY_VERSIONS_OF_SCHEMATICS = {20211123: 20211014, 20230121: 20220914, 20250114: 20241209}

_OPENED = frozenset({"version", "symbol", "pin_names", "pin_numbers"})
_GAP = r"[ \t\r\n]+"
_VALUE = rf"{_GAP}{NUMBER.pattern}(?=[ \t\r\n)])"
_END = r"[ \t\r\n]*\)"
_LOOKS_WRONG = re.compile(
    rf"\((?:xy\b(?!(?:{_VALUE}){{2}}{_END})|width\b(?!{_VALUE}{_END})"
    rf"|size\b(?!(?:{_VALUE}){{1,2}}{_END})"
    rf"|at\b(?!(?:{_VALUE}){{2,3}}(?:{_GAP}unlocked)?{_END}|[ \t\r\n]*\(xyz)"
    rf"|(?:gr|fp)_(?:line|rect|arc|circle|poly|curve){_GAP}(?:locked{_GAP})?\((?!start|center|pts))"
)
_NET_WITH_ITS_NAME = re.compile(rf"\(net{_GAP}[0-9]+{_GAP}[^ \t\r\n)]")
_NET_WITHOUT_ITS_NAME = re.compile(rf"\(net{_GAP}[0-9]+{_END}")
_BOTH_SIDES = ("Cu", "Adhes", "Paste", "SilkS", "Mask", "CrtYd", "Fab")
_COPPER = frozenset({"signal", "power", "mixed", "jumper", "auxiliary", "front", "back"})
_TRANSLATED_LAYERS = """
Adesivo.Retro Adesivo.Fronte Pasta.Retro Pasta.Fronte Serigrafia.Retro Serigrafia.Fronte
Maschera.Retro Maschera.Fronte Grafica Commenti Eco1 Eco2 Contorno.scheda
Kleju_Dolna Kleju_Gorna Pasty_Dolna Pasty_Gorna Opisowa_Dolna Opisowa_Gorna Maski_Dolna
Maski_Gorna Rysunkowa Komentarzy ECO1 ECO2 Krawedziowa
Dessous.Adhes Dessus.Adhes Dessous.Pate Dessus.Pate Dessous.SilkS Dessus.SilkS
Dessous.Masque Dessus.Masque Dessin.User Contours.Ci
""".split()
_LAYERS = frozenset(
    {
        *(f"{side}.{name}" for side in "FB" for name in _BOTH_SIDES),
        *(f"In{number}.Cu" for number in range(1, 31)),
        *(f"User.{number}" for number in range(1, 46)),
        *("Dwgs.User", "Cmts.User", "Eco1.User", "Eco2.User", "Edge.Cuts", "Margin", "Rescue"),
        *_TRANSLATED_LAYERS,
    }
)
_FIRST_LAYERS_WITH_FIXED_NAMES = 20171130
_LAST_SHEETS_WITH_UNNAMED_FIELDS = 20200310
_UNIT_AND_BODY = re.compile(r"\d+_\d+")
_ALTERNATE_BODY = re.compile(r"_\d+_([2-9]|\d\d+)$")

_UNSUPPORTED = {
    "pin_maps": "a KiCad 11 pin map",
    "pin_map_override": "a KiCad 11 pin map",
    "symbol_override": "a KiCad 11 design variant that swaps the symbol",
}


def kicad_needed(version: int, limits: dict[int, int]) -> int:
    """The oldest supported KiCad that opens a file with this format version."""
    for kicad, newest in sorted(limits.items()):
        if version <= newest:
            return kicad
    raise SExprError(
        f"its format version {version} is newer than this version of kt knows; see if there is a "
        "newer kt"
    )


def library_version_for(schematic: int) -> int:
    """The symbol library format for a symbol that is copied out of a sheet with this format.

    KiCad reads the symbols in both kinds of files with the same code, but it numbers the
    formats apart. Each release gets the number that it writes itself, so that it can open the
    library. None of the rules below starts between two numbers that belong together.
    """
    newest = SYMBOL_LIBRARY_VERSIONS[kicad_needed(schematic, SCHEMATIC_VERSIONS)]
    return _LIBRARY_VERSIONS_OF_SCHEMATICS.get(schematic, min(schematic or newest, newest))


def kicad_for_schematic(text: str) -> int:
    """The oldest supported KiCad that opens this schematic."""
    return kicad_needed(file_version(read_schematic(text)), SCHEMATIC_VERSIONS)


def kicad_for_sheets(texts: Iterable[str]) -> int:
    """The oldest supported KiCad that opens these sheets, as far as their formats are known."""
    kicad = min(SCHEMATIC_VERSIONS)
    for text in texts:
        with suppress(ValueError):
            kicad = max(kicad, kicad_for_schematic(text))
    return kicad


def _refuse_mistakes(
    text: str, root: Node, *, complete: bool = True, opened: frozenset[str] | None = None
) -> None:
    """Raise when KiCad couldn't read a file, with the line of the first mistake in it."""
    found = first_mistake(root, file_version(root), complete=complete, opened=opened)
    if found is not None:
        place, mistake = found
        line = text.count("\n", 0, place) + 1
        raise SExprError(f"line {line}: KiCad can't read {mistake}")


def _check_names(symbol: Node) -> None:
    """Raise when KiCad couldn't load a library or a sheet because of the names in this symbol.

    KiCad takes the number of a unit and of its body style out of the unit's name, which has
    to start with the name of the symbol.
    """
    name = own_name(symbol)
    for unit in symbol.all("symbol"):
        called = symbol_name(unit.text() or "")
        if not (called.startswith(name) and _UNIT_AND_BODY.fullmatch(called[len(name) + 1 :])):
            raise SExprError(
                f"KiCad can't read the symbol {name}: it has a unit called {called!r}, and not "
                f"{name}_1_1 or the like"
            )


def read_symbol_library(text: str) -> Node:
    """A ``.kicad_sym`` file with a quick look at whether KiCad can use it.

    Only what this looks at is in the tree. Whoever needs a symbol reads its block again.
    KiCad's own libraries have many megabytes, and nothing is wrong in them.
    """
    root = outline(text, "kicad_symbol_lib", _OPENED)
    if not root.children or root.children[0].head != "version":
        raise SExprError("a symbol library has to start with its format version")
    kicad_needed(file_version(root), SYMBOL_LIBRARY_VERSIONS)
    _refuse_mistakes(text, root, opened=_OPENED)
    for symbol in root.all("symbol"):
        _check_names(symbol)
    return root


def check_symbols(text: str) -> None:
    """Raise when KiCad couldn't load a ``.kicad_sym`` file because of a value in it.

    This reads every value, which ``read_symbol_library`` doesn't.
    """
    _refuse_mistakes(text, parse(text, "kicad_symbol_lib", everything=True))


def check_part(block: str) -> None:
    """Raise when no library with this symbol or footprint in it could be loaded by KiCad."""
    part = parse(block, "symbol", "footprint", everything=True)
    found = first_mistake(part, file_version(part), complete=True)
    if found is not None:
        raise SExprError(f"KiCad can't read {found[1]}")


def _check_child_sheets(text: str, sheet: Node) -> None:
    """Raise when KiCad couldn't open a sheet because a sheet in it has no name."""
    for child in sheet.all("sheet"):
        fields = {
            word.text.casefold() for field in child.all("property") for word in field.words[:2]
        }
        if not fields & {"sheetname", "sheet name"}:
            line = text.count("\n", 0, child.start) + 1
            needed = 'which needs a (property "Sheetname" ...)'
            raise SExprError(f"line {line}: KiCad can't read (sheet ...), {needed}")


def check_sheet(text: str) -> None:
    """Raise when KiCad couldn't open a sheet because of what is in it.

    What a newer format allows isn't known, and whoever uses such a sheet refuses it.
    """
    root = parse(text, "kicad_sch", everything=True)
    if file_version(root) > max(SCHEMATIC_VERSIONS.values()):
        return
    _refuse_mistakes(text, root)
    if file_version(root) > _LAST_SHEETS_WITH_UNNAMED_FIELDS:
        _check_child_sheets(text, root)
    for cache in root.all("lib_symbols"):
        for symbol in cache.all("symbol"):
            _check_names(symbol)


def _check_layers(text: str, board: Node) -> None:
    """Raise when KiCad couldn't open a board because of its list of layers.

    The copper comes first there, under any name. KiCad finds every other layer by its name.
    """
    if file_version(board) < _FIRST_LAYERS_WITH_FIXED_NAMES:
        return
    for layers in board.all("layers"):
        kinds = [layer.words[1].text for layer in layers.children]
        copper = next(
            (place for place, kind in enumerate(kinds) if kind not in _COPPER), len(kinds)
        )
        if copper < 2 or copper % 2:
            line = text.count("\n", 0, layers.start) + 1
            raise SExprError(
                f"line {line}: the list of layers has {copper} of copper at its start, and KiCad "
                "needs 2, 4, 6 and so on"
            )
        for place, layer in enumerate(layers.children):
            name = layer.words[0].text
            line = text.count("\n", 0, layer.start) + 1
            if not layer.head.isdecimal():
                raise SExprError(f"line {line}: KiCad needs a number for the layer {name}")
            if place >= copper and name not in _LAYERS:
                raise SExprError(f"line {line}: KiCad has no layer called {name!r}")


def _looks_wrong(text: str, board: Node) -> bool:
    """Whether something that isn't in the tree of a board has to be read as well."""
    tracks = board.all("segment", "arc", "via", "zone")
    pads = (pad for part in board.all("footprint", "module") for pad in part.all("pad"))
    return (
        _LOOKS_WRONG.search(text) is not None
        or any(_NET_WITH_ITS_NAME.search(text, track.start, track.end) for track in tracks)
        or any(_NET_WITHOUT_ITS_NAME.search(text, pad.start, pad.end) for pad in pads)
    )


def check_board(text: str) -> None:
    """Raise when KiCad couldn't open a board because of what is in it.

    Most of a large board are coordinates, which are only read if one looks wrong.
    """
    root = read_board(text)
    kicad_needed(file_version(root), BOARD_VERSIONS)
    _refuse_mistakes(text, root, complete=False)
    _check_layers(text, root)
    if _looks_wrong(text, root):
        _refuse_mistakes(text, parse(text, everything=True))


def read_module(text: str) -> tuple[Node, int]:
    """A ``.kicad_mod`` file, checked the way KiCad checks it, and its format version.

    Some files give an older version than their content needs.
    """
    footprint = read_footprint(text)
    root = parse(text, everything=True)
    version = file_version(root)
    if footprint.text() is None:
        raise SExprError("the footprint has no name")
    kicad_needed(version, BOARD_VERSIONS)
    _refuse_mistakes(text, root)
    for model in footprint.all("model"):
        if model.words:
            continue
        if model.first("type") is None:
            raise SExprError("KiCad can't read a 3D model without a path")
        version = max(version, _FIRST_EXTRUDED_BODY)
    return footprint, version


def unsupported_feature(text: str) -> str | None:
    """Something in a symbol or schematic that kt can't carry over safely yet.

    KiCad 11 finds a symbol's pin map by the footprint's exact library and name.
    Sealing renames that library, which would silently connect pins to other pads.
    """
    return next(
        (_UNSUPPORTED[node.head] for node in parse(text).walk() if node.head in _UNSUPPORTED),
        None,
    )


def _texts(symbol: Node, *heads: str) -> list[str]:
    return [word.text for node in symbol.walk() if node.head in heads for word in node.words]


def _uses_old_overbars(symbol: Node) -> bool:
    return any(
        "~" in value and value != "~"
        for value in _texts(symbol, "property", "name", "number", "text", "text_box")
    )


def _has_wide_arc(symbol: Node) -> bool:
    """An arc of more than 180 degrees, given as start, middle and end points."""

    def point(arc: Node, head: str) -> tuple[float, float] | None:
        found = arc.first(head)
        try:
            return (float(found.words[0].text), float(found.words[1].text)) if found else None
        except (IndexError, ValueError):
            return None

    for arc in (node for node in symbol.walk() if node.head == "arc"):
        start, middle, end = (point(arc, head) for head in ("start", "mid", "end"))
        if start is None or middle is None or end is None:
            continue
        first = (start[0] - middle[0], start[1] - middle[1])
        second = (end[0] - middle[0], end[1] - middle[1])
        length = math.hypot(*first) * math.hypot(*second)
        if length and (first[0] * second[0] + first[1] * second[1]) / length > 0.01:
            return True
    return False


def _has_blank_tilde(symbol: Node) -> bool:
    return "~" in _texts(symbol, "property", "name", "number")


def _has_undeclared_alternate_body(symbol: Node) -> bool:
    if symbol.first("body_styles") is not None:
        return False
    return any(_ALTERNATE_BODY.search(unit.text() or "") for unit in symbol.all("symbol"))


def _has_heavy_bold_text(symbol: Node) -> bool:
    for font in (node for node in symbol.walk() if node.head == "font"):
        styles = {child.head for child in font.children} | {word.text for word in font.words}
        if {"bold", "thickness"} <= styles:
            return True
    return False


@dataclass(frozen=True)
class _Rule:
    """From ``version`` on, KiCad reads symbols matched by ``affects`` differently."""

    version: int
    affects: Callable[[Node], bool]
    detail: str


_RULES = (
    _Rule(20210606, _uses_old_overbars, 'its overbars use the old "~NAME~" form'),
    _Rule(20230122, _has_wide_arc, "it has an arc that newer formats draw the other way round"),
    _Rule(20250318, _has_blank_tilde, 'it uses "~" for an empty value'),
    _Rule(20250827, _has_undeclared_alternate_body, "it has an alternate body style"),
    _Rule(20260826, _has_heavy_bold_text, "its bold text would get thicker"),
)


def changed_reading(block: str, version: int, target: int) -> str | None:
    """Why ``block`` would mean something else under a newer format, if it would."""
    if target > version and target > NEWEST_KNOWN_VERSION:
        return "this version of kt doesn't know the newer format"
    rules = [rule for rule in _RULES if version < rule.version <= target]
    symbol = parse(block) if rules else None
    return next(
        (rule.detail for rule in rules if symbol is not None and rule.affects(symbol)), None
    )
