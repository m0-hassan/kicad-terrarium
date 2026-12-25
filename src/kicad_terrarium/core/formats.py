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
from kicad_terrarium.core.footprints import board_footprints, read_board, read_footprint
from kicad_terrarium.core.sexpr import Node, SExprError, outline, parse

SYMBOL_LIBRARY_VERSIONS = {10: 20251024, 11: 20261130}
SCHEMATIC_VERSIONS = {10: 20260306, 11: 20261130}
BOARD_VERSIONS = {10: 20260206, 11: 20261031}
NEWEST_KNOWN_VERSION = SYMBOL_LIBRARY_VERSIONS[11]
_FIRST_EXTRUDED_BODY = 20260410
_LIBRARY_VERSIONS_OF_SCHEMATICS = {20211123: 20211014, 20230121: 20220914, 20250114: 20241209}

_DRAWING = frozenset(
    "arc bezier circle ellipse ellipse_arc pin polyline rectangle text text_box".split()
)
_LIBRARY_FORMS = frozenset("version generator host generator_version symbol".split())
_UNIT_FORMS = _DRAWING | {"unit_name"}
_SYMBOL_FORMS = _DRAWING | frozenset(
    "power body_styles pin_names pin_numbers associated_footprints pin_maps exclude_from_sim "
    "in_bom on_board in_pos_files duplicate_pin_numbers_are_jumpers jumper_pin_groups property "
    "extends symbol embedded_fonts embedded_files".split()
)
_SHEET_FORMS = frozenset(
    "version generator host generator_version uuid paper page title_block lib_symbols symbol "
    "image sheet junction no_connect bus_entry polyline bus wire arc circle rectangle bezier "
    "ellipse ellipse_arc rule_area netclass_flag text label global_label hierarchical_label "
    "directive_label net_chain text_box table group sheet_instances symbol_instances bus_alias "
    "embedded_fonts embedded_files".split()
)
_PLACED_FORMS = {
    "symbol": frozenset(
        "lib_name lib_id at mirror unit convert body_style exclude_from_sim in_bom on_board "
        "in_pos_files dnp pin_map_override locked passthrough fields_autoplaced uuid "
        "default_instance instances property pin custom_property".split()
    ),
    "sheet": frozenset(
        "at size exclude_from_sim in_bom on_board dnp locked fields_autoplaced stroke fill uuid "
        "property pin instances custom_property".split()
    ),
}
_FOOTPRINT_FORMS = frozenset(
    "version generator generator_version locked placed layer stackup tedit tstamp uuid at "
    "transform descr tags height property path sheetname sheetfile units autoplace_cost90 "
    "autoplace_cost180 private_layers net_tie_pad_groups duplicate_pad_numbers_are_jumpers "
    "jumper_pad_groups solder_mask_margin solder_paste_margin solder_paste_ratio "
    "solder_paste_margin_ratio clearance zone_connect thermal_width thermal_gap attr fp_text "
    "fp_text_box table fp_arc fp_circle fp_curve fp_rect fp_line fp_poly fp_ellipse "
    "fp_ellipse_arc image barcode dimension pad model zone group constraint point embedded_fonts "
    "embedded_files component_classes variant custom_property".split()
)

_BOARD_FORMS = frozenset(
    "version host generator generator_version general paper page title_block layers setup property "
    "variants net net_chains net_class gr_arc gr_curve gr_line gr_poly gr_circle gr_rect "
    "gr_ellipse gr_ellipse_arc image barcode gr_text gr_text_box drill_chart stackup_table "
    "drill_map table dimension module footprint segment arc group constraint generated via zone "
    "target point grid_item embedded_fonts embedded_files".split()
)

_PIN_FORMS = {"pin_names": frozenset({"offset", "hide"}), "pin_numbers": frozenset({"hide"})}
_CHECKED_FORMS = frozenset({"version", "symbol", *_PIN_FORMS})
_PAD_KINDS = frozenset("thru_hole smd connect np_thru_hole non_component".split())
_PAD_SHAPES = frozenset("circle rect oval trapezoid roundrect custom".split())
_FROM_A_BOARD = re.compile(r'\((?:net|layer)[ \t\r\n")]')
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
    raise SExprError(f"its format version {version} is newer than this version of kt knows")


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


def _refuse_unknown_forms(owner: Node, known: frozenset[str], place: str) -> None:
    unknown = next((child.head for child in owner.children if child.head not in known), None)
    if unknown is not None:
        raise SExprError(f"KiCad can't read the ({unknown} ...) form in {place}")


def _refuse_stray_words(owner: Node, known: int, place: str) -> None:
    """Raise when more words than ``known`` stand between the forms, such as a comment."""
    if len(owner.words) > known:
        raise SExprError(f"KiCad can't read {owner.words[known].text!r} in {place}")


def _check_symbol(symbol: Node) -> None:
    """Raise when KiCad couldn't load a library or a sheet because of this symbol.

    KiCad takes the number of a unit and of its body style out of the unit's name, which has
    to start with the name of the symbol.
    """
    if symbol.text() is None:
        raise SExprError("a symbol has no name")
    name = own_name(symbol)
    for part in (symbol, *symbol.all("symbol")):
        _refuse_stray_words(part, 1, f"the symbol {name}")
    _refuse_unknown_forms(symbol, _SYMBOL_FORMS, f"the symbol {name}")
    for pins in symbol.all(*_PIN_FORMS):
        _refuse_unknown_forms(pins, _PIN_FORMS[pins.head], f"{pins.head} of the symbol {name}")
    for unit in symbol.all("symbol"):
        _refuse_unknown_forms(unit, _UNIT_FORMS, f"the symbol {name}")
        called = symbol_name(unit.text() or "")
        if not (called.startswith(name) and _UNIT_AND_BODY.fullmatch(called[len(name) + 1 :])):
            raise SExprError(
                f"KiCad can't read the symbol {name}: it has a unit called {called!r}, and not "
                f"{name}_1_1 or the like"
            )


def read_symbol_library(text: str) -> Node:
    """A ``.kicad_sym`` file, checked the way KiCad checks it before using any of it.

    Only what these checks look at is in the tree. Whoever needs a symbol reads its block again.
    """
    root = outline(text, "kicad_symbol_lib", _CHECKED_FORMS)
    if not root.children or root.children[0].head != "version":
        raise SExprError("a symbol library has to start with its format version")
    kicad_needed(file_version(root), SYMBOL_LIBRARY_VERSIONS)
    _refuse_stray_words(root, 0, "a symbol library")
    _refuse_unknown_forms(root, _LIBRARY_FORMS, "a symbol library")
    for symbol in root.all("symbol"):
        _check_symbol(symbol)
    return root


def check_sheet(text: str) -> None:
    """Raise when KiCad couldn't open a sheet because of what is in it.

    Its editor never writes such a sheet, but scripts and AI agents do. Nets and layers from a
    board are a common mistake, and the tree leaves them out unless it is asked for everything.
    What a newer format allows isn't known, and whoever uses such a sheet refuses it.
    """
    root = parse(text, everything=True) if _FROM_A_BOARD.search(text) else read_schematic(text)
    if file_version(root) > max(SCHEMATIC_VERSIONS.values()):
        return
    _refuse_stray_words(root, 0, "the schematic")
    _refuse_unknown_forms(root, _SHEET_FORMS, "the schematic")
    for cache in root.all("lib_symbols"):
        _refuse_stray_words(cache, 0, "lib_symbols")
        _refuse_unknown_forms(cache, frozenset({"symbol"}), "lib_symbols")
        for symbol in cache.all("symbol"):
            _check_symbol(symbol)
    for item in root.all(*_PLACED_FORMS):
        place = f"a placed {item.head}"
        _refuse_stray_words(item, 0, place)
        _refuse_unknown_forms(item, _PLACED_FORMS[item.head], place)


def _check_pad(pad: Node) -> None:
    """Raise unless a pad has a number, a kind and a shape. KiCad never quotes the last two."""
    _number, *known = [*pad.words[:3], None, None, None][:3]
    for word, choices in zip(known, (_PAD_KINDS, _PAD_SHAPES), strict=True):
        if word is None or word.quoted or word.text not in choices:
            written = " ".join(word.text or '""' for word in pad.words[:3])
            raise SExprError(
                f"KiCad can't read the pad ({written} ...), which needs a number, a kind such as "
                "smd, and a shape such as rect"
            )


def check_board(text: str) -> None:
    """Raise when KiCad couldn't open a board because of what is in it."""
    root = read_board(text)
    kicad_needed(file_version(root), BOARD_VERSIONS)
    _refuse_stray_words(root, 0, "the board")
    _refuse_unknown_forms(root, _BOARD_FORMS, "the board")
    for footprint in board_footprints(root):
        _refuse_unknown_forms(footprint, _FOOTPRINT_FORMS, "a footprint on the board")
        for pad in footprint.all("pad"):
            _check_pad(pad)


def read_module(text: str) -> tuple[Node, int]:
    """A ``.kicad_mod`` file, checked the way KiCad checks it, and its format version.

    Some files give an older version than their content needs.
    """
    footprint = read_footprint(text)
    version = file_version(parse(text))
    if footprint.text() is None:
        raise SExprError("the footprint has no name")
    kicad_needed(version, BOARD_VERSIONS)
    _refuse_unknown_forms(footprint, _FOOTPRINT_FORMS, "a footprint")
    for pad in footprint.all("pad"):
        _check_pad(pad)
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
